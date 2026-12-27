import { Image } from "expo-image";
import { Text, View } from "react-native";
import { color, type } from "@/lib/theme";

const MARK = require("../../assets/images/smart_group_mark.png");
const RATIO = 894 / 239; // the mark's own width / height

/**
 * Smart Group lockup: the real logo mark (house + leaves, transparent) beside the name.
 * `suffix` is the coloured last word: "PGs" in the resident app, "Admin" in the staff app.
 */
export function Brand({ suffix = "PGs", size = 30, sub }: { suffix?: "PGs" | "Admin"; size?: number; sub?: string }) {
  return (
    <View style={{ flexDirection: "row", alignItems: "center", gap: size < 20 ? 6 : size * 0.35 }} accessibilityRole="header" accessibilityLabel={`Smart Group ${suffix}`}>
      <Image source={MARK} style={{ height: size, width: size * RATIO }} contentFit="contain" accessible={false} />
      <View style={{ flexShrink: 1 }}>
        <Text style={[type.label, { fontSize: size < 20 ? 13 : Math.max(15, size * 0.55), letterSpacing: -0.3, color: color.ink }]} numberOfLines={size < 20 ? 1 : 2}>
          Smart Group <Text style={{ color: color.accent }}>{suffix}</Text>
        </Text>
        {sub ? <Text style={[type.small, { color: color.ink3 }]} numberOfLines={1}>{sub}</Text> : null}
      </View>
    </View>
  );
}
