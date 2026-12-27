import { lazy, Suspense, type ComponentProps } from "react";
import { ActivityIndicator, View } from "react-native";

/* The QR library loads only when a QR code is first shown (meal pass, join poster), so it is not
 * part of every page's first download. */
const QRCodeImpl = lazy(() => import("react-native-qrcode-svg"));

type Props = ComponentProps<typeof QRCodeImpl> & { size: number };

export function QRCode(props: Props) {
  return (
    <Suspense fallback={<View style={{ width: props.size, height: props.size, alignItems: "center", justifyContent: "center" }}><ActivityIndicator /></View>}>
      <QRCodeImpl {...props} />
    </Suspense>
  );
}
