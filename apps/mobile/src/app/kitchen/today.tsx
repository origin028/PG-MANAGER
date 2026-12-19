import { Alert, Platform, Text, View } from "react-native";
import { CookingPot, SignOut } from "phosphor-react-native";
import { PropertyPicker } from "@/components/kit";
import { Body, Button, Card, Empty, ErrorBox, H2, LoadingCards, Screen, Title, StatStrip } from "@/components/ui";
import { propertiesError, useProperties } from "@/lib/owner";
import { useSession } from "@/lib/session";
import { color, onBrandBlack, space, type } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type Today = { current_meal: string | null; next_meal: string | null; residents: number; served: Record<string, number>; recent: { name: string; room?: string; meal: string; served_at: string }[] };
const nice = (m?: string | null) => (m ? m.charAt(0) + m.slice(1).toLowerCase() : "");

export default function KitchenToday() {
  const { signOut, me } = useSession();
  const { props, current, setCurrent, loading: propsLoading, reload: reloadProps } = useProperties();
  const { data, error, isEmptyError, loading, refreshing, reload } = useData<Today>(current ? `/kitchen/today?property_id=${current}` : null);
  const out = () => (Platform.OS === "web" ? signOut() : Alert.alert("Sign out?", undefined, [{ text: "Cancel", style: "cancel" }, { text: "Sign out", style: "destructive", onPress: signOut }]));

  return (
    <Screen onRefresh={() => { reloadProps(); reload(); }} refreshing={refreshing}>
      <Title sub={me?.full_name}>Today in the kitchen</Title>
      <PropertyPicker props={props} value={current} onChange={setCurrent} />
      {propsLoading || loading ? <LoadingCards /> : !current && propertiesError() ? <ErrorBox message={propertiesError()!} onRetry={reloadProps} /> : !current ? (
        <Empty icon={<CookingPot size={36} color={color.ink} weight="light" />} title="No home assigned yet" body="Ask your PG owner to assign your kitchen login to a property." />
      ) : error && !isEmptyError ? <ErrorBox message={error} onRetry={reload} /> : !data ? (
        <Empty icon={<CookingPot size={36} color={color.ink} weight="light" />} title="No meal data yet" body="Today's meal service summary will appear here once residents or menus are set up." />
      ) : (
        <>
          <Card tone="black" style={{ gap: space(1) }}>
            <Text style={[type.small, { color: "#ffffffaa" }]}>{data.current_meal ? "Serving now" : "Next up"}</Text>
            <Text style={{ fontSize: 34, lineHeight: 40, fontWeight: "700", letterSpacing: -1, color: onBrandBlack }}>{nice(data.current_meal ?? data.next_meal) || "Closed"}</Text>
            {data.current_meal ? (
              <Text style={[type.body, { color: "#ffffffaa" }]}>{data.served[data.current_meal] ?? 0} of {data.residents} residents served</Text>
            ) : null}
          </Card>
          <StatStrip style={{ marginTop: space(3) }} items={["BREAKFAST", "LUNCH", "DINNER"].map((m) => ({ label: `${nice(m)} served`, value: data.served[m] ?? 0 }))} />
          <H2>Recently served</H2>
          {data.recent.length ? (
            <Card style={{ paddingVertical: space(1) }}>
              {data.recent.map((r, i) => (
                <View key={i} style={{ flexDirection: "row", alignItems: "center", paddingVertical: space(3), gap: space(3), borderTopWidth: i ? 1 : 0, borderTopColor: color.line }}>
                  <View style={{ flex: 1 }}>
                    <Text style={[type.label, { color: color.ink }]}>{r.name}</Text>
                    <Body muted>{nice(r.meal)}{r.room ? `, room ${r.room}` : ""}</Body>
                  </View>
                  <Body muted>{new Date(r.served_at).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" })}</Body>
                </View>
              ))}
            </Card>
          ) : <Body muted>No one served yet today.</Body>}
        </>
      )}
      <Button title="Sign out" variant="danger" icon={<SignOut size={18} color={color.bad} />} onPress={out} style={{ marginTop: space(8) }} />
    </Screen>
  );
}
