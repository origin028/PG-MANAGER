import { Header, NoPropertyState } from "@/components/kit";
import { MenuEditor } from "@/components/menu-editor";
import { LoadingCards, Screen } from "@/components/ui";
import { useProperties } from "@/lib/owner";

export default function OwnerMenu() {
  // Follows the PG already focused from Home instead of offering a separate switcher here.
  const { props, current, loading } = useProperties();
  return (
    <Screen>
      <Header title="Food menu" sub={props.find((p) => p.id === current)?.name ?? "Residents see changes right away."} />
      {loading ? <LoadingCards /> : current ? <MenuEditor propertyId={current} /> : (
        <NoPropertyState title="No PG added yet" body="Add your first PG property to set up its weekly food menu." />
      )}
    </Screen>
  );
}
