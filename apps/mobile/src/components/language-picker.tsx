/** English / ಕನ್ನಡ / हिन्दी switch, shown on the welcome screen and the resident Profile.
 * Each language is labelled in its own script so anyone can find theirs. */
import { Text, View } from "react-native";
import { Translate } from "phosphor-react-native";
import { Segmented } from "@/components/ui";
import { LANGS, useI18n, type Lang } from "@/lib/i18n";
import { color, space, type } from "@/lib/theme";

export function LanguagePicker({ showLabel = true }: { showLabel?: boolean }) {
  const { lang, setLang, t } = useI18n();
  return (
    <View style={{ gap: space(2) }}>
      {showLabel ? (
        <View style={{ flexDirection: "row", alignItems: "center", gap: space(2) }}>
          <Translate size={18} color={color.ink3} />
          <Text style={[type.label, { color: color.ink3 }]}>{t("common.language")}</Text>
        </View>
      ) : null}
      <Segmented<Lang> value={lang} onChange={setLang} options={LANGS} />
    </View>
  );
}
