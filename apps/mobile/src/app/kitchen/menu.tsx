import { ForkKnife } from "phosphor-react-native";
import { MenuEditor } from "@/components/menu-editor";
import { PropertyPicker } from "@/components/kit";
import { Empty, LoadingCards, Screen, Title } from "@/components/ui";
import { useProperties } from "@/lib/owner";
import { color } from "@/lib/theme";

export default function KitchenMenu() {
  const { props, current, setCurrent, loading } = useProperties();
  return (
    <Screen>
      <Title sub="Changes show up in residents' apps right away.">Weekly menu</Title>
      <PropertyPicker props={props} value={current} onChange={setCurrent} />
      {loading ? <LoadingCards /> : current ? <MenuEditor propertyId={current} /> : (
        <Empty icon={<ForkKnife size={36} color={color.ink} weight="light" />} title="No home assigned yet" body="Ask your PG owner to assign your kitchen login to a property." />
      )}
    </Screen>
  );
}
