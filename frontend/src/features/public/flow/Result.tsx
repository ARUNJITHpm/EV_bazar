import { useState } from "react";

import { Bars, WhatIf, type Terms } from "./WhatIf";
import { YourDistrict } from "./YourDistrict";
import { Link } from "react-router-dom";

import { formatLakhPlain, formatRupees, formatRupeesPrecise, type Paise } from "../../../lib/money";
import { formatUtilisation } from "../../../lib/units";
import { DEMO_REPORT_ID } from "../../report/payload";
import { placeName, type AssessOut } from "./state";

/**
 * The flow's last screen - the shipped teaser, dressed for the new surface.
 *
 * Per design/DECISIONS.md (a): the hero is the breakeven threshold
 * (arithmetic), never a projected return - no model ran, so there is no
 * band to show and no point estimate to hide one behind. It is two figures,
 * the same size: running costs alone would flatter a site whose build cost
 * has not been counted. The copper is spent here.
 */

export function Result({ out, onRestart }: { out: AssessOut; onRestart: () => void }) {
  const [terms, setTerms] = useState<Terms | null>(null);
  if (out.waitlisted) {
    return (
      <Shell>
        <div className="flex flex-col gap-[18px]">
          <Eyebrow>On the waitlist</Eyebrow>
          <h1 className="max-w-[720px] text-[clamp(32px,5.2vw,54px)] leading-[1.15] font-medium">
            We will not guess at this one.
          </h1>
          <p className="max-w-[720px] text-[clamp(17px,2.2vw,19px)] leading-[1.55] text-cw-muted">
            {out.waitlist_reason}
          </p>
          {out.district && (
            <p className="font-cw-mono text-[14px] text-cw-muted">
              {placeName(out.district, out.state)} · request #{out.requests} for this spot
            </p>
          )}
        </div>
        <YourDistrict out={out} />
        <Footer onRestart={onRestart} waitlist={out} />
      </Shell>
    );
  }

  const t = out.teaser;
  if (!t) return null;
  // A result saved in this tab by an older version of the page lacks the newer
  // figures; it shows what it has.
  const whatIf = t.what_if?.full_cost_kwh_day ? t.what_if : null;

  return (
    <Shell>
      <div className="flex flex-col gap-[18px]">
        <Eyebrow>What this site must do</Eyebrow>
        {t.breakeven_kwh_day != null && t.full_cost_kwh_day != null && whatIf ? (
          <>
            <h1 className="max-w-[720px] text-[clamp(26px,4vw,40px)] leading-[1.2] font-medium">
              How much this site must sell
            </h1>
            <Bars
              large
              running={t.breakeven_kwh_day}
              full={t.full_cost_kwh_day}
              max={whatIf.max_kwh_day}
            />
            <p className="max-w-[720px] text-[clamp(17px,2.2vw,19px)] leading-[1.55]">
              This is for <span className="font-cw-mono">{t.connectors}</span> chargers of{" "}
              <span className="font-cw-mono">{t.rated_kw_each}</span> kW. The second figure pays
              back an assumed build cost of{" "}
              <span className="font-cw-mono">₹{formatLakhPlain(t.build_cost_paise)} lakh</span> over
              10 years at 12% a year. Whether the site will sell that much is the full
              report&rsquo;s question, answered as a range, never a single number.
            </p>
          </>
        ) : t.breakeven_utilisation != null ? (
          <>
            <div className="font-cw-mono text-[clamp(52px,9vw,96px)] leading-none font-medium tracking-[-0.03em] text-cw-accent">
              {formatUtilisation(t.breakeven_utilisation)}
            </div>
            <p className="max-w-[720px] text-[clamp(17px,2.2vw,19px)] leading-[1.55]">
              Utilisation to break even — sell this share of what{" "}
              <span className="font-cw-mono">{t.connectors}</span> ×{" "}
              <span className="font-cw-mono">{t.rated_kw_each}</span> kW chargers could deliver,
              about <span className="font-cw-mono">{Math.round(t.breakeven_kwh_day ?? 0)}</span> kWh
              a day, and the site covers its running costs. Whether it will get there is the full
              report&rsquo;s question, answered as a range, never a single number.
            </p>
          </>
        ) : (
          <>
            <h1 className="max-w-[720px] text-[clamp(32px,5.2vw,54px)] leading-[1.15] font-medium text-cw-negative">
              No utilisation breaks even here.
            </h1>
            <p className="max-w-[720px] text-[clamp(17px,2.2vw,19px)] leading-[1.55] text-cw-muted">
              At the assumed selling price against this state&rsquo;s tariff, every unit sold loses
              money. That is an answer, not an error — the notes below say why.
            </p>
          </>
        )}
      </div>

      {whatIf && <WhatIf teaser={t} terms={terms ?? assumed(t)} onTerms={setTerms} />}

      <YourDistrict out={out} />

      <div
        className="grid gap-7 border-y border-cw-line py-8"
        style={{ gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 200px), 1fr))" }}
      >
        <Figure
          label="Energy tariff"
          value={`${formatRupeesPrecise(t.energy_tariff_paise_per_kwh as Paise)}/kWh`}
          detail={t.tariff_source}
        />
        <Figure
          label="Assumed selling price"
          value={`${formatRupeesPrecise(t.selling_paise_per_kwh as Paise)}/kWh`}
          detail="our standard assumption"
        />
        {t.rent_paise_per_month != null && (
          <Figure
            label="Assumed rent"
            value={formatRupees(t.rent_paise_per_month)}
            detail="a month · our standard assumption"
          />
        )}
        <Figure
          label="Sanctioned load priced"
          value={`${Math.round(t.sanctioned_kva)} kVA`}
          detail={placeName(out.district, out.state)}
        />
      </div>

      {out.tier != null && (
        <p className="max-w-[720px] font-cw-mono text-[14px] text-cw-muted">
          Data tier {out.tier} — {out.tier_why}
          {out.boundary_ambiguous && " · near a district border: two tariff regimes."}
        </p>
      )}

      <div className="flex flex-col">
        <h2 className="pb-4 text-[20px] font-medium">What you told us, and what it did</h2>
        {t.taps.map((tap) => (
          <div key={tap.label} className="flex flex-col gap-1 border-t border-cw-line py-4">
            <div className="flex flex-wrap items-baseline justify-between gap-3">
              <span className="text-[17px]">{tap.label}</span>
              {!tap.provided && (
                <span className="font-cw-mono text-[13px] tracking-[0.08em] text-cw-accent">
                  SKIPPED — DEFAULT APPLIED
                </span>
              )}
            </div>
            <p className="max-w-[640px] text-[15px] text-cw-muted">{tap.effect}</p>
          </div>
        ))}
      </div>

      {t.notes.length > 0 && (
        <div className="flex max-w-[720px] flex-col gap-2">
          {t.notes.map((n) => (
            <p key={n} className="text-[15px] text-cw-muted">
              {n}
            </p>
          ))}
        </div>
      )}

      <Footer onRestart={onRestart} out={out} terms={terms} />
    </Shell>
  );
}

const assumed = (t: NonNullable<AssessOut["teaser"]>): Terms => ({
  rent: t.rent_paise_per_month,
  price: t.selling_paise_per_kwh,
});

const PRIMARY =
  "inline-flex min-h-[58px] items-center justify-center bg-cw-accent px-7 text-[17px] font-semibold text-cw-ground transition-[filter] duration-200 hover:brightness-107";

function Shell({ children }: { children: React.ReactNode }) {
  return <div className="flex max-w-[900px] flex-col gap-[clamp(32px,5vw,44px)]">{children}</div>;
}

function Eyebrow({ children }: { children: React.ReactNode }) {
  return (
    <div className="font-cw-mono text-[13px] tracking-[0.16em] text-cw-muted uppercase">
      {children}
    </div>
  );
}

function Figure({ label, value, detail }: { label: string; value: string; detail: string }) {
  return (
    <div className="flex flex-col gap-2">
      <span className="text-cw-muted">{label}</span>
      <span className="font-cw-mono text-[clamp(26px,3.6vw,36px)] font-medium tracking-[-0.02em] tabular-nums">
        {value}
      </span>
      {detail && <span className="font-cw-mono text-[13px] text-cw-muted">{detail}</span>}
    </div>
  );
}

/** Opens a WhatsApp chat with the site's reference already written, so the
 *  owner can find the saved pin without asking for it again, and with the rent
 *  and price if they chose their own, so the report is priced on the same ones.
 *  The customer still has to press send: nothing leaves their phone until then. */
export function fullReportLink(out: AssessOut, terms: Terms | null = null): string | null {
  if (!out.full_report) return null;
  const t = out.teaser;
  const own = [
    terms && t && terms.rent !== t.rent_paise_per_month
      ? ` My rent: ${formatRupees(terms.rent)} a month.`
      : "",
    terms && t && terms.price !== t.selling_paise_per_kwh
      ? ` My selling price: ${formatRupees(terms.price)} a unit.`
      : "",
  ].join("");
  const message = `Hello, I would like the full report for my site in ${placeName(out.district, out.state)}.${own} Reference: ${out.site_id}`;
  return `https://wa.me/${out.full_report.whatsapp_number}?text=${encodeURIComponent(message)}`;
}

/** The same, for a pin we cannot price yet. Nothing is stored about the person:
 *  they write to us, and the reference finds the pin. */
export function waitlistLink(out: AssessOut): string | null {
  if (!out.waitlist_whatsapp) return null;
  const place = placeName(out.district, out.state) || "a place you do not cover yet";
  const message = `Hello, please tell me when you can assess my site in ${place}. Reference: ${out.site_id}`;
  return `https://wa.me/${out.waitlist_whatsapp}?text=${encodeURIComponent(message)}`;
}

function Footer({
  onRestart,
  out,
  waitlist,
  terms = null,
}: {
  onRestart: () => void;
  out?: AssessOut;
  terms?: Terms | null;
  waitlist?: AssessOut;
}) {
  const ask = out ? fullReportLink(out, terms) : null;
  const tellMe = waitlist ? waitlistLink(waitlist) : null;
  const price = out?.full_report?.price_rupees;
  return (
    <div className="flex flex-wrap items-center justify-between gap-6">
      <p className="max-w-[460px] text-cw-muted">
        {tellMe
          ? "Send us a message and we will write back when we can assess this place."
          : ask
            ? "The full report adds how much a charger here is likely to sell, as a range, what that leaves you each month, and every check we made."
            : "The full report shows every factor we checked, including the ones that argued in this site\u2019s favour."}
        {ask && price != null && ` ₹${price.toLocaleString("en-IN")} for one site.`}
      </p>
      <div className="flex flex-wrap items-center gap-6">
        <button
          type="button"
          onClick={onRestart}
          className="inline-flex min-h-[56px] items-center text-[17px] text-cw-muted transition-colors duration-200 hover:text-cw-text"
        >
          Assess another site
        </button>
        <Link
          to={`/report/${DEMO_REPORT_ID}`}
          className={
            ask || tellMe
              ? "inline-flex min-h-[56px] items-center text-[17px] underline underline-offset-4"
              : PRIMARY
          }
        >
          {ask || tellMe ? "See a sample report" : "Read a full assessment"}
        </Link>
        {ask && (
          <a href={ask} target="_blank" rel="noopener noreferrer" className={PRIMARY}>
            Get full report on WhatsApp
          </a>
        )}
        {tellMe && (
          <a href={tellMe} target="_blank" rel="noopener noreferrer" className={PRIMARY}>
            Tell me when it is ready
          </a>
        )}
      </div>
    </div>
  );
}
