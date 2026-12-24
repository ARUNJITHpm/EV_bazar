import { PanelHeader } from "./ConsoleLayout";
import { Glossary } from "./Glossary";
import { Spend } from "./Spend";

/** PART C - what the meter in api_usage_events recorded. */
export function SpendLlm() {
  return (
    <>
      <PanelHeader
        title="Spend · LLM"
        note="What the language models have cost, split by model and by what we asked them to do — with retries counted separately, because a retry is a cost that bought nothing. The first use comes at PLAN 3.1, reading tariff PDFs."
      />
      <Glossary terms={["Cap", "Price card", "Paise"]} />
      <Spend kind="llm" />
    </>
  );
}
