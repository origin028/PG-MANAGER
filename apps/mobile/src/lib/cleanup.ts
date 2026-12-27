/** Everything on this device that belongs to the signed-in person, apart from the tokens themselves
 * (lib/api.ts). Runs on sign-out and when the session expires, so the next person to use this
 * phone or browser starts clean. Add any new per-user store here. */
import { clearDownloads } from "./download";
import { clearKycDraft } from "./kyc-draft";
import { resetOwnerState } from "./owner";
import { forgetOwnerPhone } from "./push";

/** Waits for `p`, but never longer than `ms` and never throws: sign-out must always finish. */
export const atMost = (ms: number, p: Promise<unknown>): Promise<void> =>
  Promise.race([p.then(() => {}, () => {}), new Promise<void>((r) => setTimeout(r, ms))]);

export async function clearLocalUserData(): Promise<void> {
  resetOwnerState();
  void clearDownloads();
  await atMost(3000, forgetOwnerPhone());
  await clearKycDraft(); // last: the KYC form may still be open and saving until now
}
