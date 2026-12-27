/* eslint-disable @typescript-eslint/no-require-imports -- see the note below */
import type { Icon } from "phosphor-react-native";

/* Icons the app uses, each loaded from its own file. Importing from the "phosphor-react-native"
 * index pulls all 1,500 icons (about 5.7 MB) into the web bundle, because Metro does not
 * tree-shake. require() keeps TypeScript off the library source files, which do not type-check
 * against this project; the types still come from the package. Add an icon here before using it. */
const icon = (m: { [name: string]: Icon }, name: string): Icon => m[name];

export const ArrowClockwise = icon(require("phosphor-react-native/src/icons/ArrowClockwise"), "ArrowClockwise");
export const ArrowLeft = icon(require("phosphor-react-native/src/icons/ArrowLeft"), "ArrowLeft");
export const ArrowRight = icon(require("phosphor-react-native/src/icons/ArrowRight"), "ArrowRight");
export const ArrowSquareOut = icon(require("phosphor-react-native/src/icons/ArrowSquareOut"), "ArrowSquareOut");
export const Bed = icon(require("phosphor-react-native/src/icons/Bed"), "Bed");
export const Bell = icon(require("phosphor-react-native/src/icons/Bell"), "Bell");
export const BowlFood = icon(require("phosphor-react-native/src/icons/BowlFood"), "BowlFood");
export const Buildings = icon(require("phosphor-react-native/src/icons/Buildings"), "Buildings");
export const CalendarBlank = icon(require("phosphor-react-native/src/icons/CalendarBlank"), "CalendarBlank");
export const Camera = icon(require("phosphor-react-native/src/icons/Camera"), "Camera");
export const CaretDown = icon(require("phosphor-react-native/src/icons/CaretDown"), "CaretDown");
export const CaretLeft = icon(require("phosphor-react-native/src/icons/CaretLeft"), "CaretLeft");
export const CaretRight = icon(require("phosphor-react-native/src/icons/CaretRight"), "CaretRight");
export const ChartBar = icon(require("phosphor-react-native/src/icons/ChartBar"), "ChartBar");
export const ChartLineUp = icon(require("phosphor-react-native/src/icons/ChartLineUp"), "ChartLineUp");
export const ChatCircleDots = icon(require("phosphor-react-native/src/icons/ChatCircleDots"), "ChatCircleDots");
export const Check = icon(require("phosphor-react-native/src/icons/Check"), "Check");
export const CheckCircle = icon(require("phosphor-react-native/src/icons/CheckCircle"), "CheckCircle");
export const Clock = icon(require("phosphor-react-native/src/icons/Clock"), "Clock");
export const ClockCountdown = icon(require("phosphor-react-native/src/icons/ClockCountdown"), "ClockCountdown");
export const Coffee = icon(require("phosphor-react-native/src/icons/Coffee"), "Coffee");
export const CookingPot = icon(require("phosphor-react-native/src/icons/CookingPot"), "CookingPot");
export const Copy = icon(require("phosphor-react-native/src/icons/Copy"), "Copy");
export const Crown = icon(require("phosphor-react-native/src/icons/Crown"), "Crown");
export const CurrencyInr = icon(require("phosphor-react-native/src/icons/CurrencyInr"), "CurrencyInr");
export const DoorOpen = icon(require("phosphor-react-native/src/icons/DoorOpen"), "DoorOpen");
export const DotsThreeOutline = icon(require("phosphor-react-native/src/icons/DotsThreeOutline"), "DotsThreeOutline");
export const EnvelopeSimple = icon(require("phosphor-react-native/src/icons/EnvelopeSimple"), "EnvelopeSimple");
export const Export = icon(require("phosphor-react-native/src/icons/Export"), "Export");
export const FilePdf = icon(require("phosphor-react-native/src/icons/FilePdf"), "FilePdf");
export const Fingerprint = icon(require("phosphor-react-native/src/icons/Fingerprint"), "Fingerprint");
export const ForkKnife = icon(require("phosphor-react-native/src/icons/ForkKnife"), "ForkKnife");
export const Gear = icon(require("phosphor-react-native/src/icons/Gear"), "Gear");
export const HandCoins = icon(require("phosphor-react-native/src/icons/HandCoins"), "HandCoins");
export const House = icon(require("phosphor-react-native/src/icons/House"), "House");
export const IdentificationBadge = icon(require("phosphor-react-native/src/icons/IdentificationBadge"), "IdentificationBadge");
export const IdentificationCard = icon(require("phosphor-react-native/src/icons/IdentificationCard"), "IdentificationCard");
export const Images = icon(require("phosphor-react-native/src/icons/Images"), "Images");
export const LockKey = icon(require("phosphor-react-native/src/icons/LockKey"), "LockKey");
export const LockSimple = icon(require("phosphor-react-native/src/icons/LockSimple"), "LockSimple");
export const MagnifyingGlass = icon(require("phosphor-react-native/src/icons/MagnifyingGlass"), "MagnifyingGlass");
export const Megaphone = icon(require("phosphor-react-native/src/icons/Megaphone"), "Megaphone");
export const Moon = icon(require("phosphor-react-native/src/icons/Moon"), "Moon");
export const Phone = icon(require("phosphor-react-native/src/icons/Phone"), "Phone");
export const Plus = icon(require("phosphor-react-native/src/icons/Plus"), "Plus");
export const Printer = icon(require("phosphor-react-native/src/icons/Printer"), "Printer");
export const Prohibit = icon(require("phosphor-react-native/src/icons/Prohibit"), "Prohibit");
export const QrCode = icon(require("phosphor-react-native/src/icons/QrCode"), "QrCode");
export const Receipt = icon(require("phosphor-react-native/src/icons/Receipt"), "Receipt");
export const Scan = icon(require("phosphor-react-native/src/icons/Scan"), "Scan");
export const ShareNetwork = icon(require("phosphor-react-native/src/icons/ShareNetwork"), "ShareNetwork");
export const ShieldCheck = icon(require("phosphor-react-native/src/icons/ShieldCheck"), "ShieldCheck");
export const SignOut = icon(require("phosphor-react-native/src/icons/SignOut"), "SignOut");
export const Sun = icon(require("phosphor-react-native/src/icons/Sun"), "Sun");
export const Trash = icon(require("phosphor-react-native/src/icons/Trash"), "Trash");
export const TrendUp = icon(require("phosphor-react-native/src/icons/TrendUp"), "TrendUp");
export const User = icon(require("phosphor-react-native/src/icons/User"), "User");
export const UserCheck = icon(require("phosphor-react-native/src/icons/UserCheck"), "UserCheck");
export const UserCircle = icon(require("phosphor-react-native/src/icons/UserCircle"), "UserCircle");
export const UserPlus = icon(require("phosphor-react-native/src/icons/UserPlus"), "UserPlus");
export const Users = icon(require("phosphor-react-native/src/icons/Users"), "Users");
export const Wallet = icon(require("phosphor-react-native/src/icons/Wallet"), "Wallet");
export const WarningCircle = icon(require("phosphor-react-native/src/icons/WarningCircle"), "WarningCircle");
export const WhatsappLogo = icon(require("phosphor-react-native/src/icons/WhatsappLogo"), "WhatsappLogo");
export const WifiSlash = icon(require("phosphor-react-native/src/icons/WifiSlash"), "WifiSlash");
export const Wrench = icon(require("phosphor-react-native/src/icons/Wrench"), "Wrench");
export const X = icon(require("phosphor-react-native/src/icons/X"), "X");
