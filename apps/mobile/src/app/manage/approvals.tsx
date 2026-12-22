import { router, useFocusEffect } from "expo-router";
import { useCallback } from "react";
import { Text, View } from "react-native";
import { CaretRight, UserCheck } from "phosphor-react-native";
import { Body, Button, Card, Empty, ErrorBox, LoadingCards, Screen } from "@/components/ui";
import { fmtDate } from "@/lib/dates";
import { useProperties } from "@/lib/owner";
import { PropertyPicker, Header, NoPropertyState, Initials } from "@/components/kit";
import { color, space, type } from "@/lib/theme";
import { usePaged } from "@/lib/use-data";

export type Pending = {
  resident_id: string; property_id: string; full_name: string; phone: string; email: string; property_name: string;
  occupation?: string; registered_at: string; date_of_birth?: string; emergency_contact?: string; verification_method?: string;
  house_flat_no?: string; street?: string; landmark?: string; city?: string; state?: string; pincode?: string;
};

export default function Approvals() {
  const { props, current, setCurrent, loading: propsLoading, reload: reloadProps } = useProperties();
  const { items, error, isEmptyError, loading, refreshing, reload, hasMore, loadMore, loadingMore, moreError, total } =
    usePaged<Pending>(current ? `/residents/pending-approvals?property_id=${current}&paged=true&page_size=50` : null);
  useFocusEffect(useCallback(() => { reloadProps(); reload(); }, [reloadProps, reload]));

  return (
    <Screen onRefresh={() => { reloadProps(); reload(); }} refreshing={refreshing}>
      <Header title="Approvals" sub="New residents who signed up online." />
      <PropertyPicker props={props} value={current} onChange={setCurrent} />
      {propsLoading || loading ? <LoadingCards n={2} /> : !current ? (
        <NoPropertyState title="No PG added yet" body="Add a PG first, then share its join QR code to receive resident sign-ups." />
      ) : error && !isEmptyError ? <ErrorBox message={error} onRetry={reload} /> : items.length ? (
        <View style={{ gap: space(3) }}>
          {items.map((p) => (
            <Card key={p.resident_id} onPress={() => router.push({ pathname: "/approve/[id]", params: { id: p.resident_id, data: JSON.stringify(p) } })} style={{ flexDirection: "row", alignItems: "center", gap: space(3) }}>
              <Initials name={p.full_name} size={42} />
              <View style={{ flex: 1 }}>
                <Text style={[type.label, { color: color.ink, fontSize: 16 }]}>{p.full_name}</Text>
                <Body muted>Signed up {fmtDate(p.registered_at)}</Body>
              </View>
              <CaretRight size={16} color={color.ink3} />
            </Card>
          ))}
          {moreError ? <ErrorBox message={moreError} onRetry={loadMore} /> : null}
          {hasMore ? <Button title={`Show more (${items.length} of ${total})`} variant="secondary" onPress={loadMore} loading={loadingMore} /> : null}
        </View>
      ) : <Empty icon={<UserCheck size={36} color={color.ink} weight="light" />} title="No one waiting" body="New sign-ups from the app appear here." action={<Button title="Share join QR" variant="secondary" onPress={() => router.push("/manage/join-qr")} />} />}
    </Screen>
  );
}
