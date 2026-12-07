/**
 * Real photography of Smart Group PGs properties (the same set the app uses).
 * Static imports give Next.js the dimensions and a blur placeholder, so nothing shifts while loading.
 *
 * The source files are 460px wide. They work at the sizes used on this page, but
 * full-resolution originals (1600px+) would make the large tiles sharper on retina screens.
 */
import p01 from "@/assets/photos/pg_property_01.jpg";
import p02 from "@/assets/photos/pg_property_02.jpg";
import p03 from "@/assets/photos/pg_property_03.jpg";
import p04 from "@/assets/photos/pg_property_04.jpg";
import p05 from "@/assets/photos/pg_property_05.jpg";
import p06 from "@/assets/photos/pg_property_06.jpg";
import p07 from "@/assets/photos/pg_property_07.jpg";
import p08 from "@/assets/photos/pg_property_08.jpg";
import p09 from "@/assets/photos/pg_property_09.jpg";
import p10 from "@/assets/photos/pg_property_10.jpg";

export const PHOTO = {
  building: { src: p01, alt: "Smart Group PG building exterior" },
  twinRoom: { src: p02, alt: "Furnished twin-sharing bedroom" },
  bathroom: { src: p03, alt: "Attached tiled bathroom" },
  dining: { src: p04, alt: "Common dining hall" },
  bedroom: { src: p05, alt: "Twin bedroom with wardrobe" },
  reception: { src: p06, alt: "Reception lobby" },
  lounge: { src: p07, alt: "Lobby lounge seating" },
  foyer: { src: p08, alt: "Glass entrance foyer" },
  counter: { src: p09, alt: "Dining area and serving counter" },
  lift: { src: p10, alt: "Elevator lobby" },
} as const;

export type Photo = (typeof PHOTO)[keyof typeof PHOTO];
