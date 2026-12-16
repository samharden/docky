import { useEffect, useMemo, useRef, useState } from "react";
import {
  api,
  compile,
  edit as applyEdit,
  initialize,
  locations,
  type Answers,
  type InterviewSession,
  type Project,
  type Question,
  type Result,
  type Value,
} from "./types";

type Draft = {
  key: string;
  page: number;
  answers: Answers;
  png?: string;
  text?: string;
  values?: Record<string, string>;
  overflow?: string[];
  error?: string;
};

export function useLivePreview(
  project: Project,
  enabled: boolean,
  page: number,
  setPage: (page: number) => void,
  initialSession?: InterviewSession,
) {
  const { revision, id } = project;
  const revKey = `${id}:${revision}`;
  const plan = useMemo(
    () => compile(project.spec.questions),
    [project.spec.questions],
  );
  const [entry, setEntry] = useState<{ key: string; result: Result }>(() => ({
    key: revKey,
    result:
      initialSession && initialSession.revision === revision
        ? initialize(plan, {
            mode: "new",
            answers: initialSession.answers,
            touched: initialSession.touched,
            today: initialSession.today,
          })
        : initialize(plan, { mode: "new" }),
  }));
  const [draft, setDraft] = useState<Draft>();
  const [last, setLast] = useState("");
  const [retry, setRetry] = useState(0);
  const typing = useRef(false);
  const flush = useRef<(() => void) | null>(null);

  let state = entry.result;
  if (entry.key !== revKey) {
    const fresh = initialize(plan, { mode: "new" });
    state = fresh;
    setEntry({ key: revKey, result: fresh });
    setDraft(undefined);
    setLast("");
    typing.current = false;
  }

  const { answers, touched } = state;
  const hasAnswers = Object.values(answers).some(Boolean);
  const live = enabled && hasAnswers;

  // A project revision, new matter or example starts with no previous image.
  function startNew(
    questions: Question[] = project.spec.questions,
    targetKey: string = revKey,
  ) {
    typing.current = false;
    setLast("");
    setDraft(undefined);
    const nextPlan =
      questions === project.spec.questions ? plan : compile(questions);
    setEntry({
      key: targetKey,
      result: initialize(nextPlan, { mode: "new" }),
    });
  }

  function loadSnapshot(
    nextAnswers: Answers,
    questions: Question[] = project.spec.questions,
    targetKey: string = revKey,
  ) {
    typing.current = false;
    setLast("");
    setDraft(undefined);
    const nextPlan =
      questions === project.spec.questions ? plan : compile(questions);
    setEntry({
      key: targetKey,
      result: initialize(nextPlan, {
        mode: "snapshot",
        answers: nextAnswers,
      }),
    });
  }

  function edit(question: string, value: Value, text = false) {
    typing.current = text;
    setLast(question);
    setEntry((prev) => {
      const base =
        prev.key === revKey ? prev.result : initialize(plan, { mode: "new" });
      return {
        key: revKey,
        result: applyEdit(plan, base, question, value),
      };
    });
    const spots = project.fields
      .filter((f) => project.spec.bindings[f.id].question === question)
      .flatMap(locations);
    if (spots.length && !spots.some((s) => s.page === page))
      setPage(spots[0].page);
  }

  function complete() {
    typing.current = false;
    flush.current?.();
  }

  useEffect(() => {
    if (!live) {
      setDraft(undefined);
      return;
    }
    const request = new AbortController();
    const snapshot = { key: revKey, answers, page };
    // Tab or blur flushes the pending edit. A pause lets the user see the
    // current field even if they never leave it. Ignore late responses.
    const render = () => {
      clearTimeout(timer);
      flush.current = null;
      api<{
        png?: string;
        text?: string;
        values?: Record<string, string>;
        overflow: string[];
      }>(
        "projects/" + id + "/preview",
        { page, revision, answers },
        request.signal,
      )
        .then((data) => {
          if (!request.signal.aborted) setDraft({ ...snapshot, ...data });
        })
        .catch((error) => {
          if (!request.signal.aborted)
            setDraft({ ...snapshot, error: error.message });
        });
    };
    const timer = window.setTimeout(render, typing.current ? 450 : 40);
    flush.current = render;
    return () => {
      clearTimeout(timer);
      flush.current = null;
      request.abort();
    };
  }, [id, revision, revKey, page, answers, live, retry]);

  const displayed =
    live && draft?.key === revKey && draft?.page === page ? draft : undefined;
  const ready = displayed?.answers === answers;
  const highlights =
    enabled && last
      ? project.fields
          .filter((f) => project.spec.bindings[f.id].question === last)
          .flatMap(locations)
          .filter(
            (f) =>
              f.page === page &&
              (!f.option || !answers[last] || answers[last] === f.option),
          )
      : [];

  function reveal() {
    document
      .querySelector(".paper .answer-location")
      ?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }

  useEffect(() => {
    if (!enabled || !last) return;
    const frame = requestAnimationFrame(reveal);
    return () => cancelAnimationFrame(frame);
  }, [enabled, page, last, answers]);

  return {
    revKey,
    plan,
    state,
    answers,
    touched,
    startNew,
    loadSnapshot,
    edit,
    complete,
    highlights,
    reveal,
    text: displayed?.text,
    values: displayed?.values,
    image: displayed?.png
      ? "data:image/png;base64," + displayed.png
      : undefined,
    loading: live && !ready,
    overflow: ready ? displayed?.overflow : undefined,
    error: ready ? displayed?.error : undefined,
    retry: () => setRetry((n) => n + 1),
  };
}
