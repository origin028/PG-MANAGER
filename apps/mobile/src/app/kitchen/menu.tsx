import { View } from "react-native";
import { ForkKnife } from "phosphor-react-native";
import { MenuEditor } from "@/components/menu-editor";
import { Empty, LoadingCards, Screen, Segmented, Title } from "@/components/ui";
import { useProperties } from "@/lib/owner";
import { color, space } from "@/lib/theme";

export default function KitchenMenu() {
  const { props, current, setCurrent, loading } = useProperties();
  return (
    <Screen>
      <Title sub="Changes show up in residents' apps right away.">Weekly menu</Title>
      {props.length > 1 ? <View style={{ marginBottom: space(3) }}><Segmented value={current ?? ""} onChange={setCurrent} options={props.map((p) => ({ value: p.id, label: p.name }))} /></View> : null}
      {loading ? <LoadingCards /> : current ? <MenuEditor propertyId={current} /> : (
        <Empty icon={<ForkKnife size={36} color={color.ink} weight="light" />} title="No home assigned yet" body="Ask your PG owner to assign your kitchen login to a property." />
      )}
    </Screen>
  );
}
