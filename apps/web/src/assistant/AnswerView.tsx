import type { ReactNode } from "react";
import { Link } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { sourceLink } from "../documents/sourceLink.ts";
import {
  ABSTENTION_REASONS,
  KNOWN_ERRORS,
  type Evidence,
  type RunResponse,
  type RunView,
} from "./runState.ts";

const MARKER_GROUP = /\[(S[1-9][0-9]?(?:\s*,\s*S[1-9][0-9]?)*)\]/g;

/** Splits answer text into text nodes and links for markers listed in `citations` only. */
export function renderAnswer(response: RunResponse): ReactNode[] {
  const answer = response.answer ?? "";
  const cited = new Map(response.citations.map((c) => [c.marker, c]));
  const out: ReactNode[] = [];
  let last = 0;
  let key = 0;
  for (const match of answer.matchAll(MARKER_GROUP)) {
    const index = match.index;
    if (index > last) out.push(answer.slice(last, index));
    const markers = (match[1] ?? "").split(",").map((m) => m.trim());
    markers.forEach((marker, i) => {
      if (i > 0) out.push(" ");
      const anchor = cited.get(marker)?.anchors[0];
      if (anchor === undefined) {
        out.push(`[${marker}]`);
        return;
      }
      const target = sourceLink(anchor);
      out.push(
        <Link
          key={key++}
          to={target.to}
          params={target.params}
          search={target.search}
          className="citation-link"
        >
          {`[${marker}]`}
        </Link>,
      );
    });
    last = index + match[0].length;
  }
  if (last < answer.length) out.push(answer.slice(last));
  return out;
}

const STAGE_NAMES = new Set(["retrieving", "generating", "checking_citations"]);

function EvidencePanel({ evidence }: { evidence: Evidence[] }) {
  const { t } = useTranslation();
  if (evidence.length === 0) return null;
  return (
    <section aria-label={t("assistant.evidence.title")}>
      <h3>{t("assistant.evidence.title")}</h3>
      <ol>
        {evidence.map((e) => (
          <li key={e.marker} data-testid="evidence-item">
            <p>
              {t("assistant.evidence.rank", { rank: e.rank })} |{" "}
              {t("assistant.evidence.score", { score: e.score.toFixed(4) })} |{" "}
              {e.used ? t("assistant.evidence.used") : t("assistant.evidence.unused")}
            </p>
            {e.anchors.map((a) =>
              a.exact ? (
                <p key={a.anchor_id} dir="auto">
                  <q>{a.exact}</q>
                </p>
              ) : null,
            )}
          </li>
        ))}
      </ol>
    </section>
  );
}

export default function AnswerView({ run }: { run: RunView }) {
  const { t } = useTranslation();
  const errorText = (code: string) =>
    (KNOWN_ERRORS as readonly string[]).includes(code)
      ? t(`assistant.error.${code}`)
      : t("assistant.error.generic");
  const response = run.response;
  const abstained = response !== null && response.status === "abstained";
  const reason = response?.abstention_reason;
  return (
    <div aria-live="polite">
      {run.conn !== null && <p data-testid="conn-status">{t(`assistant.conn.${run.conn}`)}</p>}
      {run.stages.length > 0 && (
        <ul aria-label={t("assistant.stages.title")}>
          {run.stages.map((s) => (
            <li key={s}>{STAGE_NAMES.has(s) ? t(`assistant.stage.${s}`) : s}</li>
          ))}
        </ul>
      )}
      {run.draft !== "" && (
        <section aria-label={t("assistant.draft.label")} data-testid="draft">
          <p>
            <strong>{t("assistant.draft.checking")}</strong>
          </p>
          <p dir="auto" style={{ whiteSpace: "pre-wrap" }}>
            {run.draft}
          </p>
        </section>
      )}
      {run.approval !== null && run.phase === "running" && (
        <p role="status">
          {t("assistant.approval.waiting")} <Link to="/tasks">{t("assistant.approval.link")}</Link>
        </p>
      )}
      {run.phase === "cancelled" && <p role="status">{t("assistant.cancelled")}</p>}
      {run.phase === "failed" && <p role="alert">{errorText(run.failCode ?? "generic")}</p>}
      {run.phase === "completed" && response !== null && (
        <section aria-label={t("assistant.answer.label")} data-testid="answer">
          {abstained ? (
            <p role="status">
              {t("assistant.abstained")}{" "}
              {reason !== null && reason !== undefined && ABSTENTION_REASONS.includes(reason)
                ? t(`assistant.abstain.${reason}`)
                : t("assistant.abstain.generic")}
            </p>
          ) : (
            <>
              {response.status === "ungrounded" && (
                <p role="status">
                  <strong>{t("assistant.ungrounded")}</strong>
                </p>
              )}
              <p dir="auto" style={{ whiteSpace: "pre-wrap" }}>
                {renderAnswer(response)}
              </p>
              {response.citations.length > 0 && (
                <ul aria-label={t("assistant.citations.title")}>
                  {response.citations.map((c) => (
                    <li key={c.marker}>
                      <span>{`[${c.marker}]`}</span>{" "}
                      {c.anchors.map((a) =>
                        a.exact ? (
                          <q key={a.anchor_id} dir="auto">
                            {a.exact}
                          </q>
                        ) : null,
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </section>
      )}
      <EvidencePanel evidence={run.evidence} />
    </div>
  );
}
