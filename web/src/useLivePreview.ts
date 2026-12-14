import { useEffect, useRef, useState } from "react";
import {
  activeAnswers,
  api,
  locations,
  type Answers,
  type Project,
} from "./types";

type Draft = {
  page: number;
  answers: Answers;
  png?: string;
  overflow?: string[];
  error?: string;
};

export function useLivePreview(
  project: Project,
  enabled: boolean,
  page: number,
  setPage: (page: number) => void,
  initialAnswers: Answers = {},
) {
  const [answers, update] = useState<Answers>(initialAnswers);
  const [draft, setDraft] = useState<Draft>();
  const [last, setLast] = useState("");
  const [retry, setRetry] = useState(0);
  const typing = useRef(false);
  const flush = useRef<(() => void) | null>(null);
  const { revision, id } = project;
  const hasAnswers = Object.values(answers).some(Boolean);
  const live = enabled && hasAnswers;

  // A project revision, new matter or example starts with no previous image.
  function setAnswers(next: Answers) {
    typing.current = false;
    setLast("");
    setDraft(undefined);
    update(activeAnswers(project.spec.questions, next));
  }
  function edit(question: string, next: Answers, text = false) {
    typing.current = text;
    setLast(question);
    update(activeAnswers(project.spec.questions, next));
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
    const snapshot = { answers, page };
    // Tab or blur flushes the pending edit. A pause lets the user see the
    // current field even if they never leave it. Ignore late responses.
    const render = () => {
      clearTimeout(timer);
      flush.current = null;
      api<{ png: string; overflow: string[] }>(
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
  }, [id, revision, page, answers, live, retry]);

  const displayed = live && draft?.page === page ? draft : undefined;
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
    answers,
    setAnswers,
    edit,
    complete,
    highlights,
    reveal,
    image: displayed?.png
      ? "data:image/png;base64," + displayed.png
      : undefined,
    loading: live && !ready,
    overflow: ready ? displayed?.overflow : undefined,
    error: ready ? displayed?.error : undefined,
    retry: () => setRetry((n) => n + 1),
  };
}
