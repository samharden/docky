import { useEffect, useState } from "react";
import { Sparkles, LoaderCircle } from "lucide-react";
import { Modal, AISettings, cost, type Usage } from "./AISettings";
import { api, intersects, rowsOf, type Placement, type Project } from "./types";

type Hit = {
  box: number[] | null;
  confidence?: number;
  tokens: number;
  type?: "text" | "check";
};
type Suggestion = {
  item: Placement;
  score: number;
  source: "reviewed" | "uncertain" | "extra";
};
type Props = {
  whole: boolean;
  p: Project;
  page: number;
  items: Placement[];
  close: () => void;
  add: (i: Placement[]) => void;
};
function overlaps([x, y, w, h]: number[], [a, b, c, d]: number[]) {
  return (
    Math.min(x + w, a + c) > Math.max(x, a) &&
    Math.min(y + h, b + d) > Math.max(y, b)
  );
}
export function LocateField({ p, page, items, close, add, whole }: Props) {
  const [description, setDescription] = useState("");
  const [image, setImage] = useState<{ png: string; digest: string }>();
  const [suggestions, setSuggestions] = useState<Suggestion[]>();
  const [checked, setChecked] = useState<number[]>([]);
  const [highlight, setHighlight] = useState<number>();
  const [tokens, setTokens] = useState(0);
  const [hit, setHit] = useState<Hit>();
  const [usage, setUsage] = useState<Usage>();
  const [settings, setSettings] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const url = "projects/" + p.id + "/locate";
  const revision = p.revision;
  useEffect(() => {
    Promise.all([
      api<Usage>("jev"),
      api<{ png: string; digest: string }>(url + "-preview", {
        page,
        revision,
      }),
    ])
      .then(([u, i]) => {
        setImage(i);
        setUsage(u);
      })
      .catch((e) => setError(e.message));
  }, [url, revision, page]);
  async function locate() {
    if (!image || !usage?.configured || busy) return;
    setBusy(true);
    setError("");
    try {
      const consent = {
        revision,
        page,
        preview_hash: image.digest,
        send_image: true,
      };
      if (whole) {
        const data = await api<{ tokens: number; suggestions: Suggestion[] }>(
          url + "-page",
          consent,
        );
        const fresh = data.suggestions.filter(
          (s) => !items.some((f) => intersects(f, s.item)),
        );
        setSuggestions(fresh);
        setChecked(
          fresh.flatMap((s, i) => (s.source === "reviewed" ? [i] : [])),
        );
        setTokens(data.tokens);
      } else {
        setHit(await api<Hit>(url, { ...consent, description }));
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const box = hit?.box;
  const duplicate =
    box &&
    items.some(
      (f) => f.page === page && rowsOf(f).some((b) => overlaps(box, b)),
    );
  return (
    <Modal
      title={whole ? "Find fields with Jev" : "Locate with Jev"}
      wide
      close={() => {
        if (!busy) close();
      }}
    >
      {settings && (
        <AISettings close={() => setSettings(false)} changed={setUsage} />
      )}
      <div className="ai-body locator">
        <div className="locate-sheet">
          {image && (
            <img
              alt={"Blank page " + page + " for Jev"}
              src={"data:image/png;base64," + image.png}
            />
          )}
          {suggestions?.flatMap((s, i) =>
            rowsOf(s.item).map(([x, y, w, h], j) => (
              <button
                type="button"
                key={i + "-" + j}
                title={s.item.label}
                aria-label={"Review region " + (i + 1) + " line " + (j + 1)}
                className={
                  "review-region " +
                  (checked.includes(i) ? "included " : "") +
                  (highlight === i ? "focused" : "")
                }
                onClick={() => {
                  setHighlight(i);
                  document
                    .getElementById("jev-field-" + i)
                    ?.focus({ preventScroll: true });
                  document
                    .getElementById("jev-field-" + i)
                    ?.scrollIntoView({ block: "nearest" });
                }}
                style={{
                  left: x * 100 + "%",
                  top: y * 100 + "%",
                  width: w * 100 + "%",
                  height: h * 100 + "%",
                }}
              />
            )),
          )}
          {box && (
            <div
              className="target-box"
              style={{
                left: box[0] * 100 + "%",
                top: box[1] * 100 + "%",
                width: box[2] * 100 + "%",
                height: box[3] * 100 + "%",
              }}
            />
          )}
        </div>
        <div>
          <b>Page {page} · Experimental</b>
          {whole ? (
            !suggestions && (
              <p>
                Jev will review the fields Docky detects and search the whole
                page for missing ones. Review the results before adding them.
                Existing placements stay in place.
              </p>
            )
          ) : (
            <>
              <p>
                Describe one missing field and where it appears. Include the
                section if the same label appears twice.
              </p>
              <label>
                Field to find
                <input
                  disabled={busy}
                  value={description}
                  maxLength={170}
                  placeholder="Fax number under Other party"
                  onChange={(e) => {
                    setDescription(e.target.value);
                    setHit(undefined);
                    setError("");
                  }}
                />
              </label>
            </>
          )}
          {error && (
            <div role="alert" className="ai-error">
              {error}
            </div>
          )}
          {usage && suggestions ? (
            <>
              <p role="status">
                {suggestions.length} new suggestions · {tokens.toLocaleString()}{" "}
                input tokens · {cost(tokens, usage.rate)}
              </p>
              {suggestions.length ? (
                <>
                  <small>
                    Check the outlines. Uncertain matches and extra fields start
                    unchecked. Edit labels after adding.
                  </small>
                  <div className="page-hits">
                    {suggestions.map(({ item, score, source }, i) => (
                      <label
                        key={i}
                        onMouseEnter={() => setHighlight(i)}
                        onFocus={() => setHighlight(i)}
                        className={highlight === i ? "current-hit" : ""}
                      >
                        <input
                          type="checkbox"
                          id={"jev-field-" + i}
                          checked={checked.includes(i)}
                          onChange={(e) =>
                            setChecked(
                              e.target.checked
                                ? [...checked, i]
                                : checked.filter((n) => n !== i),
                            )
                          }
                        />
                        <span>
                          {item.label}
                          <small>
                            {item.lines?.length
                              ? rowsOf(item).length + " lines"
                              : item.type === "text"
                                ? "Text"
                                : "Checkbox"}{" "}
                            ·{" "}
                            {source === "extra"
                              ? "New location"
                              : source === "uncertain"
                                ? "Check manually"
                                : "Reviewed"}{" "}
                            · {Math.round(score * 100)}%
                          </small>
                        </span>
                      </label>
                    ))}
                  </div>
                  <div className="row wrap">
                    <button
                      onClick={() =>
                        setChecked(
                          checked.length === suggestions.length
                            ? []
                            : suggestions.map((_, i) => i),
                        )
                      }
                    >
                      {checked.length === suggestions.length
                        ? "Clear all"
                        : "Select all"}
                    </button>
                    <button
                      className="primary"
                      disabled={!checked.length}
                      onClick={() =>
                        add(
                          suggestions
                            .filter((_, i) => checked.includes(i))
                            .map((s) => s.item),
                        )
                      }
                    >
                      Add selected ({checked.length})
                    </button>
                  </div>
                </>
              ) : (
                <p>
                  No new locations. Existing fields were skipped. You can also
                  draw a missing field.
                </p>
              )}
            </>
          ) : usage && hit ? (
            <div role="status">
              <p>
                {hit.tokens.toLocaleString()} input tokens ·{" "}
                {cost(hit.tokens, usage.rate)}
              </p>
              {box ? (
                <>
                  <p>
                    <b>
                      {hit.type === "check" ? "Checkbox" : "Text field"} ·{" "}
                      {Math.round(hit.confidence! * 100)}% confidence
                    </b>
                  </p>
                  {duplicate ? (
                    <div className="ai-error">
                      This overlaps a field already on the page. Move or remove
                      that field first.
                    </div>
                  ) : (
                    <>
                      <p>
                        Check the outlined position. You can adjust the label
                        and size after adding it.
                      </p>
                      <button
                        className="primary"
                        onClick={() =>
                          add([
                            {
                              box,
                              type: hit.type!,
                              page,
                              label: description.trim(),
                            },
                          ])
                        }
                      >
                        Add suggested field
                      </button>
                    </>
                  )}
                </>
              ) : (
                <p>
                  No clear match. Try a more specific description or draw the
                  field manually.
                </p>
              )}
              <button className="plain" onClick={() => setHit(undefined)}>
                Try another description
              </button>
            </div>
          ) : (
            <>
              <p className="ai-meter">
                Sending shares the entire image shown here and{" "}
                {whole ? "the detected coordinates" : "your description"}
                with TypeSafe. Use only public blank forms. This uses your saved
                key and may incur a charge.
              </p>
              {usage && !usage.configured ? (
                <button onClick={() => setSettings(true)}>AI settings</button>
              ) : (
                <button
                  className="primary"
                  disabled={
                    !image || busy || (!whole && description.trim().length < 2)
                  }
                  onClick={locate}
                >
                  {busy ? (
                    <>
                      <LoaderCircle className="spin" />
                      Locating…
                    </>
                  ) : (
                    <>
                      <Sparkles />
                      Send page to Jev
                    </>
                  )}
                </button>
              )}
            </>
          )}
        </div>
      </div>
    </Modal>
  );
}
