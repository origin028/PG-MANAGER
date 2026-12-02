import { Header } from "@/components/kit";
import { MenuEditor } from "@/components/menu-editor";
import { Body, Screen } from "@/components/ui";
import { useProperties } from "@/lib/owner";

export default function OwnerMenu() {
  // Follows the PG already focused from Home instead of offering a separate switcher here.
  const { props, current } = useProperties();
  return (
    <Screen>
      <Header title="Food menu" sub={props.find((p) => p.id === current)?.name ?? "Residents see changes right away."} />
      {current ? <MenuEditor propertyId={current} /> : <Body muted>Add a property first.</Body>}
    </Screen>
  );
}
