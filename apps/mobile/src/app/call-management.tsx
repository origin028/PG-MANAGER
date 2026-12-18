import { Pressable, Text, View } from "react-native";
import { ChatCircleText, Phone, UserCircle } from "phosphor-react-native";
import { Header } from "@/components/kit";
import { Body, Card, Empty, ErrorBox, LoadingCards, Screen } from "@/components/ui";
import { callPhone, openWhatsapp, telUrl, whatsappUrl } from "@/lib/phone";
import { color, radius, space, type } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type Contact = { id: string; name: string; role: string; phone: string; availability_hours?: string; is_emergency?: boolean };
type Contacts = {
  property_name: string; property_phone?: string | null;
  property_manager?: Contact | null; night_caretaker_security?: Contact | null; staff_contacts: Contact[];
};

const greeting = (propertyName: string) => `Hi, I'm a resident at ${propertyName} and wanted to reach out.`;

function ContactRow({ c, propertyName }: { c: Contact; propertyName: string }) {
  const canCall = !!telUrl(c.phone);
  const canWhatsapp = !!whatsappUrl(c.phone, greeting(propertyName));
  return (
    <Card style={{ gap: space(3) }}>
      <View style={{ flexDirection: "row", alignItems: "center", gap: space(3) }}>
        <View style={{ width: 44, height: 44, borderRadius: radius.md, backgroundColor: color.cream, alignItems: "center", justifyContent: "center" }}>
          <UserCircle size={24} color={color.ink} weight="light" />
        </View>
        <View style={{ flex: 1 }}>
          <Text style={[type.label, { color: color.ink, fontSize: 16 }]}>{c.name}</Text>
          <Body muted style={{ fontSize: 13 }}>{c.role}{c.availability_hours ? `, ${c.availability_hours}` : ""}</Body>
        </View>
      </View>
      <View style={{ flexDirection: "row", gap: space(2) }}>
        <Pressable disabled={!canCall} accessibilityRole="button" accessibilityState={{ disabled: !canCall }} onPress={() => callPhone(c.phone)} style={{ flex: 1, opacity: canCall ? 1 : 0.4, flexDirection: "row", alignItems: "center", justifyContent: "center", gap: space(2), height: 46, borderRadius: radius.pill, backgroundColor: color.ink }}>
          <Phone size={17} color={color.onAccent} weight="fill" />
          <Text style={[type.label, { color: color.bg }]}>Call</Text>
        </Pressable>
        <Pressable disabled={!canWhatsapp} accessibilityRole="button" accessibilityState={{ disabled: !canWhatsapp }} onPress={() => openWhatsapp(c.phone, greeting(propertyName))} style={{ flex: 1, opacity: canWhatsapp ? 1 : 0.4, flexDirection: "row", alignItems: "center", justifyContent: "center", gap: space(2), height: 46, borderRadius: radius.pill, borderWidth: 1, borderColor: color.line }}>
          <ChatCircleText size={17} color={color.ink} weight="fill" />
          <Text style={[type.label, { color: color.ink }]}>WhatsApp</Text>
        </Pressable>
      </View>
    </Card>
  );
}

export default function CallManagement() {
  const c = useData<Contacts>("/resident/property-contacts");

  return (
    <Screen onRefresh={c.reload} refreshing={c.refreshing}>
      <Header title="Call management" sub={c.data?.property_name} />
      {c.loading ? <LoadingCards n={2} /> : c.error && !c.isEmptyError ? <ErrorBox message={c.error} onRetry={c.reload} /> : c.data ? (
        <View style={{ gap: space(3) }}>
          {c.data.property_manager ? <ContactRow c={c.data.property_manager} propertyName={c.data.property_name} /> : null}
          {c.data.night_caretaker_security ? <ContactRow c={c.data.night_caretaker_security} propertyName={c.data.property_name} /> : null}
          {(Array.isArray(c.data.staff_contacts) ? c.data.staff_contacts : []).map((s) => <ContactRow key={s.id} c={s} propertyName={c.data!.property_name} />)}
          {!c.data.property_manager && !c.data.night_caretaker_security && !(Array.isArray(c.data.staff_contacts) && c.data.staff_contacts.length) ? (
            <Empty icon={<Phone size={36} color={color.ink} weight="light" />} title="No contacts added yet" body="Your PG hasn't added staff contact numbers." />
          ) : null}
        </View>
      ) : (
        <Empty icon={<Phone size={36} color={color.ink} weight="light" />} title="No contacts added yet" body="Your PG hasn't added staff contact numbers." />
      )}
    </Screen>
  );
}
