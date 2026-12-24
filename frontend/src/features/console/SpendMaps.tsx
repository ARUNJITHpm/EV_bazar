import { PanelHeader } from "./ConsoleLayout";
import { Glossary } from "./Glossary";
import { Spend } from "./Spend";

/** PART C - what the meter in api_usage_events recorded. */
export function SpendMaps() {
  return (
    <>
      <PanelHeader
        title="Spend · Maps"
        note="What the paid map and geocoding providers have cost this month, how close that is to the cap, and where it is heading by month end. Cost per address and the free-share funnel already live on the Geocoding panel."
      />
      <Glossary terms={["Cap", "Price card", "Paise", "Append-only"]} />
      <Spend kind="maps" />
    </>
  );
}
