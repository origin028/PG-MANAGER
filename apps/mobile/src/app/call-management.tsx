import { Pressable, Text, View } from "react-native";
import { Buildings, Phone, UserCircle, WhatsappLogo } from "@/components/icons";
import { Header } from "@/components/kit";
import { toast } from "@/components/motion";
import { Body, Card, ErrorBox, LoadingCards, Screen } from "@/components/ui";
import { callPhone, cleanPhone, openWhatsapp, telUrl, whatsappUrl } from "@/lib/phone";
import { color, radius, space, type } from "@/lib/theme";
import { useData } from "@/lib/use-data";

type Contact = { id: string; name: string; role: string; phone?: string | null; availability_hours?: string | null; is_emergency?: boolean };
type Contacts = {
  property_name: string;
  property_phone?: string | null;
  property_manager?: Contact | null;
  owner_contact?: Contact | null;
  night_caretaker_security?: Contact | null;
  staff_contacts: Contact[];
};

function ContactCard({
  heading,
  personName,
  phone,
  message,
  icon,
}: {
  heading: string;
  personName?: string | null;
  phone?: string | null;
  message: string;
  icon: React.ReactNode;
}) {
  const validPhone = cleanPhone(phone);
  const canCall = !!telUrl(phone);
  const canWhatsapp = !!whatsappUrl(phone, message);
  const displayPhone = validPhone ? `+91 ${validPhone}` : null;

  return (
    <Card style={{ gap: space(3.5) }}>
      <View style={{ flexDirection: "row", alignItems: "center", gap: space(3) }}>
        <View style={{ width: 46, height: 46, borderRadius: radius.md, backgroundColor: color.accentSoft, alignItems: "center", justifyContent: "center" }}>
          {icon}
        </View>
        <View style={{ flex: 1 }}>
          <Text style={[type.label, { color: color.ink, fontSize: 16 }]}>{heading}</Text>
          {personName ? <Body muted style={{ fontSize: 13 }}>{personName}</Body> : null}
          <Text style={[type.body, { color: displayPhone ? color.ink2 : color.ink3, fontWeight: displayPhone ? "600" : "400", marginTop: 2, fontVariant: ["tabular-nums"] }]}>
            {displayPhone ?? "Contact number not available"}
          </Text>
        </View>
      </View>

      <View style={{ flexDirection: "row", gap: space(2.5) }}>
        <Pressable
          disabled={!canCall}
          accessibilityRole="button"
          accessibilityLabel={`Call ${heading}`}
          accessibilityState={{ disabled: !canCall }}
          onPress={() => callPhone(phone)}
          style={{
            flex: 1,
            opacity: canCall ? 1 : 0.4,
            flexDirection: "row",
            alignItems: "center",
            justifyContent: "center",
            gap: space(2),
            minHeight: 46,
            borderRadius: radius.md,
            backgroundColor: color.accent,
          }}
        >
          <Phone size={18} color={color.onAccent} weight="fill" />
          <Text style={[type.label, { color: color.onAccent }]}>Call</Text>
        </Pressable>

        <Pressable
          disabled={!canWhatsapp}
          accessibilityRole="button"
          accessibilityLabel={`WhatsApp ${heading}`}
          accessibilityState={{ disabled: !canWhatsapp }}
          onPress={() => openWhatsapp(phone, message, () => toast("WhatsApp is not installed or could not be opened.", "error"))}
          style={{
            flex: 1,
            opacity: canWhatsapp ? 1 : 0.4,
            flexDirection: "row",
            alignItems: "center",
            justifyContent: "center",
            gap: space(2),
            minHeight: 46,
            borderRadius: radius.md,
            borderWidth: 1,
            borderColor: color.line,
            backgroundColor: color.card,
          }}
        >
          <WhatsappLogo size={20} color={color.ok} weight="fill" />
          <Text style={[type.label, { color: color.ink }]}>WhatsApp</Text>
        </Pressable>
      </View>
    </Card>
  );
}

export default function CallManagement() {
  const c = useData<Contacts>("/resident/property-contacts");

  const mgmtPhone = c.data?.property_manager?.phone || c.data?.property_phone || null;
  const mgmtName = c.data?.property_manager?.name || c.data?.property_name || null;
  const ownerPhone = c.data?.owner_contact?.phone || null;
  const ownerName = c.data?.owner_contact?.name || null;

  return (
    <Screen onRefresh={c.reload} refreshing={c.refreshing}>
      <Header title="Call Management" sub={c.data?.property_name} />
      {c.loading ? (
        <LoadingCards n={2} />
      ) : c.error && !c.isEmptyError ? (
        <ErrorBox message={c.error} onRetry={c.reload} />
      ) : (
        <View style={{ gap: space(3.5) }}>
          <ContactCard
            heading="Contact Property Management"
            personName={mgmtName}
            phone={mgmtPhone}
            message="Hello, I need assistance regarding my PG accommodation."
            icon={<Buildings size={24} color={color.accent} />}
          />
          <ContactCard
            heading="Contact Owner"
            personName={ownerName}
            phone={ownerPhone}
            message="Hello, I need assistance regarding my PG."
            icon={<UserCircle size={24} color={color.accent} />}
          />
        </View>
      )}
    </Screen>
  );
}
