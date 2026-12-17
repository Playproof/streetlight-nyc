import { StreetlightApp } from "@/components/StreetlightApp";

export const dynamic = "force-dynamic";

export default function LocaleAspPage() {
  const donateUrl = process.env.DONATE_URL || process.env.NEXT_PUBLIC_DONATE_URL || "";
  return <StreetlightApp suiteApp="asp" donateUrl={donateUrl} />;
}
