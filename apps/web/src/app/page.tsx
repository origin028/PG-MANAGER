import { Nav } from "@/components/landing/nav";
import { Hero } from "@/components/landing/hero";
import { Marquee } from "@/components/landing/marquee";
import { Inside } from "@/components/landing/inside";
import { Rooms } from "@/components/landing/rooms";
import { Amenities } from "@/components/landing/amenities";
import { Story } from "@/components/landing/story";
import { DepositPromise } from "@/components/landing/promise";
import { Join } from "@/components/landing/join";
import { Faq } from "@/components/landing/faq";
import { Footer, Visit } from "@/components/landing/footer";

export default function Home() {
  return (
    <>
      <span id="top" />
      <Nav />
      <main>
        <Hero />
        <Marquee />
        <Inside />
        <Rooms />
        <Amenities />
        <Story />
        <DepositPromise />
        <Join />
        <Faq />
        <Visit />
      </main>
      <Footer />
    </>
  );
}
