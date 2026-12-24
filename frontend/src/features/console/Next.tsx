import type { components } from "@/api/schema";

import { useConsole } from "./api";
import { PanelHeader } from "./ConsoleLayout";
import { Heading, Loading } from "./kit";

type Out = components["schemas"]["ForecastOut"];

const STAGES = [
  { when: "now", title: "Now: before selling the first report" },
  { when: "next", title: "Next: make the forecast stronger" },
  { when: "later", title: "Later: more places and more data" },
] as const;

const WHO = { you: "You", code: "Code", both: "You and code" } as const;

export function Next() {
  const q = useConsole<Out>("/forecast");
  return (
    <>
      <PanelHeader
        title="What's next"
        note="The plan in order. An item is marked done only when the live system shows it. The full build history is on Progress."
      />
      <Loading query={q} />
      {q.data &&
        STAGES.map(({ when, title }) => (
          <section key={when} className="mb-10 max-w-3xl">
            <Heading>{title}</Heading>
            <ol>
              {q.data.plan
                .filter((p) => p.when === when)
                .map((p) => (
                  <li
                    key={p.title}
                    className="flex flex-wrap justify-between gap-x-6 border-t border-rule py-3"
                  >
                    <div className="max-w-prose">
                      <p className="text-[14px] font-bold">{p.title}</p>
                      <p className="mt-0.5 text-[13px] text-ink-muted">{p.why}</p>
                    </div>
                    <p className="text-[13px] text-ink-muted">
                      {p.done ? <span className="text-ok">Done</span> : WHO[p.who]}
                    </p>
                  </li>
                ))}
            </ol>
          </section>
        ))}
    </>
  );
}
