import { Image, type ImageSource } from "expo-image";
import { router, useFocusEffect } from "expo-router";
import { useCallback, useEffect, useRef, useState, type ComponentRef } from "react";
import { AccessibilityInfo, Platform, ScrollView, Text, View, type NativeScrollEvent, type NativeSyntheticEvent } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { Brand } from "@/components/brand";
import { LanguagePicker } from "@/components/language-picker";
import { AppFooter } from "@/components/consent";
import { Reveal } from "@/components/motion";
import { Button } from "@/components/ui";
import { DEMO } from "@/demo"; // DEMO-MODE
import { DemoEntry } from "@/demo/demo-entry"; // DEMO-MODE
import { useI18n } from "@/lib/i18n";
import { useWide } from "@/lib/layout";
import { brandBlack, color, radius, space, type } from "@/lib/theme";


type GalleryPhoto = {
  source: ImageSource;
  aspectRatio: number;
  label: string;
};

const PG_GALLERY_PHOTOS: GalleryPhoto[] = [
  { source: require("../../../assets/images/pg_property_01.jpg"), aspectRatio: 0.72, label: "Smart Group PG building exterior" },
  { source: require("../../../assets/images/pg_property_02.jpg"), aspectRatio: 0.72, label: "Furnished twin-sharing bedroom" },
  { source: require("../../../assets/images/pg_property_09.jpg"), aspectRatio: 1.5, label: "Dining area" },
  { source: require("../../../assets/images/pg_property_04.jpg"), aspectRatio: 1.5, label: "Common dining hall" },
  { source: require("../../../assets/images/pg_property_05.jpg"), aspectRatio: 1.5, label: "Twin bedroom with wardrobe" },
  { source: require("../../../assets/images/pg_property_06.jpg"), aspectRatio: 0.68, label: "Reception lobby" },
  { source: require("../../../assets/images/pg_property_07.jpg"), aspectRatio: 1.5, label: "Lobby lounge seating" },
  { source: require("../../../assets/images/pg_property_08.jpg"), aspectRatio: 0.68, label: "Glass entrance foyer" },
  { source: require("../../../assets/images/pg_property_09.jpg"), aspectRatio: 1.5, label: "Dining area and counter" },
  { source: require("../../../assets/images/pg_property_10.jpg"), aspectRatio: 0.72, label: "Elevator lobby" },
];

const GALLERY_GAP = 10;
const SCROLL_SPEED_PX_PER_SEC = 36;
const REPEATED_GALLERY_PHOTOS = [...PG_GALLERY_PHOTOS, ...PG_GALLERY_PHOTOS, ...PG_GALLERY_PHOTOS];


function PgPropertyGallery({ height }: { height: number }) {
  const scrollRef = useRef<ComponentRef<typeof ScrollView> | null>(null);
  const offsetRef = useRef(0);
  const interactingRef = useRef(false);
  const initializedRef = useRef(false);
  const resumeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastWriteRef = useRef(0);
  const [focused, setFocused] = useState(true);
  const [reduceMotion, setReduceMotion] = useState(false);

  const cycleWidth = PG_GALLERY_PHOTOS.reduce(
    (sum, p) => sum + Math.round(height * p.aspectRatio) + GALLERY_GAP,
    0,
  );

  useEffect(() => {
    let alive = true;
    AccessibilityInfo.isReduceMotionEnabled()
      .then((v) => { if (alive) setReduceMotion(v); })
      .catch(() => {});
    const sub = AccessibilityInfo.addEventListener("reduceMotionChanged", (v) => setReduceMotion(v));
    return () => { alive = false; sub.remove(); };
  }, []);

  useFocusEffect(
    useCallback(() => {
      setFocused(true);
      return () => setFocused(false);
    }, []),
  );

  const normalizeOffset = useCallback((x: number) => {
    if (cycleWidth <= 0) return x;
    if (x >= cycleWidth * 2 || x < cycleWidth) {
      return cycleWidth + (((x % cycleWidth) + cycleWidth) % cycleWidth);
    }
    return x;
  }, [cycleWidth]);

  useEffect(() => {
    initializedRef.current = false;
  }, [cycleWidth]);

  useEffect(() => {
    if (!focused || reduceMotion || cycleWidth <= 0) return;

    let rafId: number | null = null;
    let lastTime = 0;

    const tick = (now: number) => {
      if (lastTime === 0) {
        lastTime = now;
      } else if (!interactingRef.current && scrollRef.current) {
        const dt = Math.min(0.05, Math.max(0, (now - lastTime) / 1000));
        lastTime = now;
        if (dt > 0) {
          let next = offsetRef.current + SCROLL_SPEED_PX_PER_SEC * dt;
          if (next >= cycleWidth * 2) next -= cycleWidth;
          else if (next < cycleWidth) next += cycleWidth;
          offsetRef.current = next;
          // The time math above still runs every frame (cheap), but on web the actual
          // scrollTo DOM write forces a layout/paint -- at this crawl speed (36px/sec) nothing
          // looks different writing it 20x/sec instead of 60x/sec, and it's 3x less main-thread
          // work on the very first screen every visitor loads, before they've even signed in.
          if (Platform.OS !== "web" || now - lastWriteRef.current >= 50) {
            lastWriteRef.current = now;
            scrollRef.current.scrollTo({ x: next, animated: false });
          }
        }
      } else {
        lastTime = now;
      }
      rafId = requestAnimationFrame(tick);
    };

    rafId = requestAnimationFrame(tick);
    return () => {
      if (rafId !== null) cancelAnimationFrame(rafId);
      if (resumeTimerRef.current) {
        clearTimeout(resumeTimerRef.current);
        resumeTimerRef.current = null;
      }
    };
  }, [focused, reduceMotion, cycleWidth]);

  const pauseScroll = () => {
    interactingRef.current = true;
    if (resumeTimerRef.current) {
      clearTimeout(resumeTimerRef.current);
      resumeTimerRef.current = null;
    }
  };

  const scheduleResume = () => {
    if (resumeTimerRef.current) clearTimeout(resumeTimerRef.current);
    resumeTimerRef.current = setTimeout(() => {
      const normalized = normalizeOffset(offsetRef.current);
      if (normalized !== offsetRef.current) {
        offsetRef.current = normalized;
        scrollRef.current?.scrollTo({ x: normalized, animated: false });
      }
      interactingRef.current = false;
    }, 900);
  };

  const handleScroll = (e: NativeSyntheticEvent<NativeScrollEvent>) => {
    offsetRef.current = e.nativeEvent.contentOffset.x;
  };

  return (
    <ScrollView
      ref={scrollRef}
      horizontal
      showsHorizontalScrollIndicator={false}
      scrollEventThrottle={16}
      onContentSizeChange={() => {
        if (!initializedRef.current && cycleWidth > 0) {
          initializedRef.current = true;
          offsetRef.current = cycleWidth;
          scrollRef.current?.scrollTo({ x: cycleWidth, animated: false });
        }
      }}
      onTouchStart={pauseScroll}
      onTouchEnd={scheduleResume}
      onTouchCancel={scheduleResume}
      onScrollBeginDrag={pauseScroll}
      onScrollEndDrag={scheduleResume}
      onMomentumScrollEnd={scheduleResume}
      onScroll={handleScroll}
      style={{ height }}
      contentContainerStyle={{ alignItems: "center", paddingLeft: GALLERY_GAP }}
    >
      {REPEATED_GALLERY_PHOTOS.map((photo, index) => (
        <View
          key={`${photo.label}-${index}`}
          style={{
            width: Math.round(height * photo.aspectRatio),
            height,
            marginRight: GALLERY_GAP,
            borderRadius: radius.md + 4,
            overflow: "hidden",
            backgroundColor: "#22231f",
          }}
        >
          <Image
            source={photo.source}
            style={{ width: "100%", height: "100%" }}
            contentFit="cover"
            accessibilityLabel={photo.label}
          />
        </View>
      ))}
    </ScrollView>
  );
}

function Actions() {
  const { t } = useI18n();
  return (
    <View style={{ gap: space(3) }}>
      {DEMO && <DemoEntry />}{/* DEMO-MODE */}
      <Button title={t("welcome.liveHere")} onPress={() => router.push("/resident-login")} style={{ alignSelf: "stretch" }} />
      <Button title={t("welcome.join")} variant="secondary" onPress={() => router.push("/join")} style={{ alignSelf: "stretch" }} />
    </View>
  );
}

export default function Welcome() {
  const wide = useWide();
  const { t } = useI18n();
  const [galleryHeight, setGalleryHeight] = useState(176);

  if (wide) {
    // Desktop: the real property gallery runs through a full-height ink panel on the left;
    // the two ways in sit on the right.
    return (
      <View style={{ flex: 1, flexDirection: "row", backgroundColor: color.bg }}>
        <View style={{ flex: 1.15, padding: space(4) }}>
          <View style={{ flex: 1, borderRadius: radius.lg + 8, overflow: "hidden", backgroundColor: brandBlack, justifyContent: "center" }}>
            <PgPropertyGallery height={420} />
          </View>
        </View>
        <ScrollView style={{ flex: 1 }} contentContainerStyle={{ flexGrow: 1, paddingHorizontal: space(12), paddingTop: space(10), paddingBottom: space(6) }}>
          <View style={{ flex: 1, justifyContent: "center", alignItems: "center" }}>
          <View style={{ maxWidth: 440, width: "100%", gap: space(9) }}>
            <Reveal index={0}><Brand size={34} /></Reveal>
            <Reveal index={1}>
              <Text style={{ fontSize: 68, lineHeight: 68, fontWeight: "700", letterSpacing: -3, color: color.ink }}>{t("welcome.hero")}</Text>
              <Text style={[type.body, { color: color.ink3, marginTop: space(5), fontSize: 18, lineHeight: 27 }]}>{t("welcome.subWide")}</Text>
            </Reveal>
            <Reveal index={2}><Actions /></Reveal>
            <LanguagePicker />
          </View>
          </View>
          <AppFooter style={{ marginTop: space(10) }} />
        </ScrollView>
      </View>
    );
  }
  return (
    <SafeAreaView style={{ flex: 1, backgroundColor: color.bg }}>
      <View style={{ flex: 1, padding: space(5), gap: space(5) }}>
        <Reveal index={0}><Brand size={28} /></Reveal>
        <View
          style={{ flex: 1, minHeight: 140, justifyContent: "center", borderRadius: radius.lg + 8, overflow: "hidden", backgroundColor: brandBlack }}
          onLayout={(e) => {
            const h = Math.round(e.nativeEvent.layout.height - 24);
            if (h >= 124 && Math.abs(h - galleryHeight) > 4) {
              setGalleryHeight(Math.min(300, h));
            }
          }}
        >
          <PgPropertyGallery height={galleryHeight} />
        </View>
        <Reveal index={1}>
          <Text style={[type.hero, { color: color.ink }]}>{t("welcome.hero")}</Text>
          <Text style={[type.body, { color: color.ink3, marginTop: space(2) }]}>{t("welcome.sub")}</Text>
        </Reveal>
        <Reveal index={2}><Actions /></Reveal>
        <View style={{ alignSelf: "center" }}><LanguagePicker showLabel={false} /></View>
        <AppFooter />
      </View>
    </SafeAreaView>
  );
}
