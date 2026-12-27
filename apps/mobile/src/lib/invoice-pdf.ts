/**
 * Pure TypeScript standards-compliant PDF 1.4 invoice generator (zero external dependencies).
 * Embeds the real Smart Group PGs JPEG logo as a /DCTDecode XObject when available, saves to
 * device cache, and opens Android's share/PDF viewer (or downloads directly on web).
 */
import { Image, Platform } from "react-native";

const LOGO_MODULE = require("../../assets/images/smart_group_pgs_logo.jpg");

export type InvoicePdfData = {
  propertyName: string;
  residentName: string;
  roomNumber?: string | null;
  bedNumber?: string | null;
  invoiceNumber: string;
  receiptNumber?: string | null;
  billingMonth: string;
  monthlyRent?: number | null;
  securityDeposit?: number | null;
  otherChargesLabel?: string | null;
  otherChargesAmount?: number | null;
  totalAmount: number;
  amountPaid: number;
  remainingBalance: number;
  paymentMethod?: string | null;
  paymentDate?: string | null;
  paymentStatus: string;
  transactionRef?: string | null;
};

type JpegInfo = { bytes: Uint8Array; width: number; height: number };

const pdfText = (s: string) =>
  String(s)
    .replace(/₹/g, "Rs. ")
    .replace(/[•·]/g, " - ")
    .replace(/[\u0900-\u0DFF]+(?:[\s\u0900-\u0DFF]*[\u0900-\u0DFF])?/g, "(name in app)")
    .replace(/[^\x20-\x7E]/g, " ")
    .replace(/\\/g, "\\\\")
    .replace(/\(/g, "\\(")
    .replace(/\)/g, "\\)");

const fmtInr = (n: number) =>
  `Rs. ${Number(n || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

const encoder = new TextEncoder();
const toBytes = (str: string) => encoder.encode(str);

function concatBytes(parts: Uint8Array[]): Uint8Array {
  let len = 0;
  for (const p of parts) len += p.length;
  const out = new Uint8Array(len);
  let off = 0;
  for (const p of parts) {
    out.set(p, off);
    off += p.length;
  }
  return out;
}

function readJpegSize(bytes: Uint8Array): { width: number; height: number } | null {
  if (bytes.length < 4 || bytes[0] !== 0xff || bytes[1] !== 0xd8) return null;
  let i = 2;
  while (i + 9 < bytes.length) {
    if (bytes[i] !== 0xff) { i++; continue; }
    const marker = bytes[i + 1];
    if (marker === 0xc0 || marker === 0xc1 || marker === 0xc2) {
      const height = (bytes[i + 5] << 8) | bytes[i + 6];
      const width = (bytes[i + 7] << 8) | bytes[i + 8];
      return width > 0 && height > 0 ? { width, height } : null;
    }
    const segLen = (bytes[i + 2] << 8) | bytes[i + 3];
    if (segLen < 2) break;
    i += 2 + segLen;
  }
  return null;
}

async function loadLogoJpeg(): Promise<JpegInfo | null> {
  try {
    const resolved = Image.resolveAssetSource(LOGO_MODULE);
    if (!resolved?.uri) return null;
    const res = await fetch(resolved.uri);
    if (!res.ok) return null;
    const buf = await res.arrayBuffer();
    const bytes = new Uint8Array(buf);
    const dim = readJpegSize(bytes);
    if (!dim) return null;
    return { bytes, width: dim.width, height: dim.height };
  } catch {
    return null;
  }
}

function bytesToBase64(bytes: Uint8Array): string {
  const chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  let out = "";
  for (let i = 0; i < bytes.length; i += 3) {
    const b0 = bytes[i];
    const b1 = i + 1 < bytes.length ? bytes[i + 1] : 0;
    const b2 = i + 2 < bytes.length ? bytes[i + 2] : 0;
    const n = (b0 << 16) | (b1 << 8) | b2;
    out += chars[(n >> 18) & 63];
    out += chars[(n >> 12) & 63];
    out += i + 1 < bytes.length ? chars[(n >> 6) & 63] : "=";
    out += i + 2 < bytes.length ? chars[n & 63] : "=";
  }
  return out;
}

/** Build raw PDF 1.4 bytes for an invoice, optionally embedding the Smart Group PG JPEG logo. */
export function buildInvoicePdfBytes(d: InvoicePdfData, logo: JpegInfo | null): Uint8Array {
  const W = 595; // A4 width in pt
  const H = 842; // A4 height in pt
  const M = 42;
  const cmds: string[] = [];

  const text = (x: number, y: number, s: string, size = 10, bold = false, rgb = "0.08 0.10 0.09") => {
    cmds.push(`${rgb} rg BT ${bold ? "/F2" : "/F1"} ${size} Tf ${x} ${y} Td (${pdfText(s)}) Tj ET`);
  };
  const rightText = (rightX: number, y: number, s: string, size = 10, bold = false, rgb = "0.08 0.10 0.09") => {
    const estW = pdfText(s).length * size * (bold ? 0.54 : 0.49);
    text(Math.max(M, rightX - estW), y, s, size, bold, rgb);
  };
  const rect = (x: number, y: number, w: number, h: number, fillRgb?: string, strokeRgb?: string) => {
    if (fillRgb) cmds.push(`${fillRgb} rg ${x} ${y} ${w} ${h} re f`);
    if (strokeRgb) cmds.push(`${strokeRgb} RG 0.7 w ${x} ${y} ${w} ${h} re S`);
  };
  const line = (x1: number, y1: number, x2: number, y2: number, rgb = "0.86 0.89 0.87") => {
    cmds.push(`${rgb} RG 0.7 w ${x1} ${y1} m ${x2} ${y2} l S`);
  };

  // Top brand header strip
  rect(0, H - 108, W, 108, "0.09 0.22 0.16");
  if (logo) {
    const targetH = 54;
    const targetW = Math.min(110, (logo.width / logo.height) * targetH);
    rect(M - 4, H - 82, targetW + 8, targetH + 8, "1 1 1");
    cmds.push(`q ${targetW.toFixed(2)} 0 0 ${targetH.toFixed(2)} ${M} ${H - 78} cm /Im1 Do Q`);
    text(M + targetW + 18, H - 48, "SMART GROUP PGs", 17, true, "1 1 1");
    text(M + targetW + 18, H - 66, d.propertyName || "Resident Invoice", 11, false, "0.78 0.90 0.83");
  } else {
    text(M, H - 50, "SMART GROUP PGs", 19, true, "1 1 1");
    text(M, H - 68, d.propertyName || "Resident Invoice", 11, false, "0.78 0.90 0.83");
  }
  // Fully paid is a receipt; anything still owed is an invoice.
  const paidUp = d.remainingBalance <= 0 && d.amountPaid > 0;
  rightText(W - M, H - 48, paidUp ? "RECEIPT" : "INVOICE", 18, true, "1 1 1");
  rightText(W - M, H - 66, d.invoiceNumber, 10, false, "0.78 0.90 0.83");

  // Status pill
  const stUpper = d.paymentStatus.toUpperCase();
  const badgeBg = stUpper === "PAID" ? "0.89 0.95 0.92" : stUpper === "PENDING" ? "0.98 0.94 0.86" : "0.98 0.91 0.91";
  const badgeFg = stUpper === "PAID" ? "0.11 0.44 0.28" : stUpper === "PENDING" ? "0.54 0.33 0.00" : "0.70 0.15 0.12";
  rect(W - M - 94, H - 96, 94, 20, badgeBg);
  text(W - M - 82, H - 90, `STATUS: ${d.paymentStatus.toUpperCase()}`, 8, true, badgeFg);

  // Two-column metadata cards
  let y = H - 140;
  const colW = (W - M * 2 - 14) / 2;
  rect(M, y - 92, colW, 102, "0.97 0.98 0.97", "0.87 0.89 0.87");
  rect(M + colW + 14, y - 92, colW, 102, "0.97 0.98 0.97", "0.87 0.89 0.87");

  text(M + 12, y - 6, "BILLED TO", 8, true, "0.38 0.42 0.39");
  text(M + 12, y - 26, d.residentName || "Resident", 12, true);
  text(M + 12, y - 44, `Property: ${d.propertyName || "-"}`, 9.5, false, "0.24 0.27 0.25");
  if (d.roomNumber || d.bedNumber) {
    text(M + 12, y - 60, `Room: ${d.roomNumber || "-"}  |  Bed: ${d.bedNumber || "-"}`, 9.5, false, "0.24 0.27 0.25");
  }
  text(M + 12, y - 76, `Billing Month: ${d.billingMonth || "-"}`, 9.5, false, "0.24 0.27 0.25");

  const rx = M + colW + 26;
  text(rx, y - 6, "PAYMENT DETAILS", 8, true, "0.38 0.42 0.39");
  text(rx, y - 26, `Invoice No.: ${d.invoiceNumber}`, 9.5, true);
  text(rx, y - 44, `Receipt No.: ${d.receiptNumber || "-"}`, 9.5, false, "0.24 0.27 0.25");
  text(rx, y - 60, `Method: ${d.paymentMethod || "-"}`, 9.5, false, "0.24 0.27 0.25");
  text(rx, y - 76, `Payment Date: ${d.paymentDate || "-"}`, 9.5, false, "0.24 0.27 0.25");

  // Charges table
  y -= 130;
  rect(M, y - 24, W - M * 2, 26, "0.93 0.95 0.93", "0.86 0.89 0.87");
  text(M + 12, y - 14, "DESCRIPTION", 9, true, "0.24 0.27 0.25");
  rightText(W - M - 12, y - 14, "AMOUNT (INR)", 9, true, "0.24 0.27 0.25");
  y -= 24;

  const rows: [string, string][] = [];
  if (d.monthlyRent != null && d.monthlyRent > 0) rows.push([`Monthly Rent (${d.billingMonth})`, fmtInr(d.monthlyRent)]);
  if (d.otherChargesAmount != null && d.otherChargesAmount > 0) {
    rows.push([d.otherChargesLabel || "Other Charges", fmtInr(d.otherChargesAmount)]);
  }
  if (!rows.length) rows.push([`Invoice Charge (${d.billingMonth})`, fmtInr(d.totalAmount)]);
  if (d.securityDeposit != null && d.securityDeposit > 0) {
    rows.push(["Security Deposit (held on stay)", fmtInr(d.securityDeposit)]);
  }

  for (const [desc, amt] of rows) {
    y -= 28;
    rect(M, y, W - M * 2, 28, undefined, "0.90 0.92 0.90");
    text(M + 12, y + 10, desc, 10);
    rightText(W - M - 12, y + 10, amt, 10, true);
  }

  // Totals box
  y -= 34;
  const boxX = W - M - 240;
  const boxW = 240;
  rect(boxX, y - 66, boxW, 86, "0.97 0.98 0.97", "0.86 0.89 0.87");
  text(boxX + 12, y + 2, "Total Amount", 10, false, "0.35 0.39 0.36");
  rightText(boxX + boxW - 12, y + 2, fmtInr(d.totalAmount), 10, true);
  line(boxX + 10, y - 8, boxX + boxW - 10, y - 8);
  text(boxX + 12, y - 24, "Amount Paid", 10, false, "0.11 0.44 0.28");
  rightText(boxX + boxW - 12, y - 24, fmtInr(d.amountPaid), 10, true, "0.11 0.44 0.28");
  line(boxX + 10, y - 34, boxX + boxW - 10, y - 34);
  text(boxX + 12, y - 52, "Remaining Balance", 11, true, d.remainingBalance > 0 ? "0.70 0.15 0.12" : "0.08 0.10 0.09");
  rightText(boxX + boxW - 12, y - 52, fmtInr(d.remainingBalance), 11, true, d.remainingBalance > 0 ? "0.70 0.15 0.12" : "0.08 0.10 0.09");

  if (d.transactionRef) {
    text(M, y - 24, `Transaction / UTR Ref: ${d.transactionRef}`, 9, false, "0.38 0.42 0.39");
  }

  // Footer
  line(M, 78, W - M, 78);
  text(M, 60, "This is a computer-generated invoice from Smart Group PGs. No physical signature required.", 8.5, false, "0.45 0.49 0.46");
  text(M, 46, "For billing queries, please reach out to your Property Manager via Call Management in the app.", 8.5, false, "0.45 0.49 0.46");

  const streamBytes = toBytes(cmds.join("\n") + "\n");
  const objects: Uint8Array[] = [];

  objects.push(toBytes("<< /Type /Catalog /Pages 2 0 R >>"));
  objects.push(toBytes("<< /Type /Pages /Kids [3 0 R] /Count 1 >>"));
  const xObjPart = logo ? " /XObject << /Im1 7 0 R >>" : "";
  objects.push(
    toBytes(
      `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${W} ${H}] ` +
        `/Resources << /Font << /F1 5 0 R /F2 6 0 R >>${xObjPart} >> /Contents 4 0 R >>`,
    ),
  );
  objects.push(concatBytes([toBytes(`<< /Length ${streamBytes.length} >>\nstream\n`), streamBytes, toBytes("endstream")]));
  objects.push(toBytes("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"));
  objects.push(toBytes("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"));
  if (logo) {
    objects.push(
      concatBytes([
        toBytes(
          `<< /Type /XObject /Subtype /Image /Width ${logo.width} /Height ${logo.height} ` +
            `/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ${logo.bytes.length} >>\nstream\n`,
        ),
        logo.bytes,
        toBytes("\nendstream"),
      ]),
    );
  }

  const chunks: Uint8Array[] = [toBytes("%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")];
  const offsets: number[] = [];
  let cursor = chunks[0].length;

  for (let i = 0; i < objects.length; i++) {
    offsets.push(cursor);
    const head = toBytes(`${i + 1} 0 obj\n`);
    const tail = toBytes("\nendobj\n");
    chunks.push(head, objects[i], tail);
    cursor += head.length + objects[i].length + tail.length;
  }

  const xrefStart = cursor;
  const count = objects.length + 1;
  let xref = `xref\n0 ${count}\n0000000000 65535 f \n`;
  for (const off of offsets) xref += `${String(off).padStart(10, "0")} 00000 n \n`;
  xref += `trailer\n<< /Size ${count} /Root 1 0 R /Info << /Title (${pdfText(`Invoice ${d.invoiceNumber}`)}) /Producer (Smart Group PGs) >> >>\nstartxref\n${xrefStart}\n%%EOF\n`;
  chunks.push(toBytes(xref));

  return concatBytes(chunks);
}

/** Generates the invoice PDF and downloads (web) or opens the native share/open sheet (Android/iOS). */
export async function downloadInvoicePdf(data: InvoicePdfData): Promise<void> {
  const logo = await loadLogoJpeg();
  const pdfBytes = buildInvoicePdfBytes(data, logo);
  const safeName = (data.invoiceNumber || "invoice").replace(/[^A-Za-z0-9_-]/g, "_");
  const filename = `invoice_${safeName}.pdf`;

  if (Platform.OS === "web") {
    const ab = pdfBytes.buffer.slice(pdfBytes.byteOffset, pdfBytes.byteOffset + pdfBytes.byteLength) as ArrayBuffer;
    const blob = new Blob([ab], { type: "application/pdf" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
    return;
  }

  // Phone only: loaded here so the web bundle does not carry the file-system and share-sheet code.
  const [{ Directory, File, Paths }, Sharing] = await Promise.all([import("expo-file-system"), import("expo-sharing")]);
  const dir = new Directory(Paths.cache, "downloads");
  dir.create({ idempotent: true });
  const file = new File(dir, filename);
  file.create({ overwrite: true });
  file.write(bytesToBase64(pdfBytes), { encoding: "base64" });

  if (await Sharing.isAvailableAsync()) {
    await Sharing.shareAsync(file.uri, { mimeType: "application/pdf", dialogTitle: filename });
  } else {
    throw new Error("PDF sharing is not available on this device.");
  }
}
