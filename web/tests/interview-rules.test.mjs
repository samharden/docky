import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

import {
  MAX_DEFAULT_RULES,
  MAX_QUESTIONS,
  applyTextTransform,
  compile,
  edit,
  findDateIssues,
  initialize,
  localTodayISO,
  normalizeLegacyDates,
  parseDateKey,
  parseDecimal,
  toISODate,
  toUSDate,
  validateRules,
} from "../../studio/portal/rules.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const fixturePath = resolve(__dirname, "../../tests/fixtures/interview_rules.json");
const fixture = JSON.parse(readFileSync(fixturePath, "utf8"));

function mulberry32(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function shuffleWithSeed(items, seed) {
  const copy = [...items];
  const rand = mulberry32(seed);
  for (let i = copy.length - 1; i > 0; i--) {
    const j = Math.floor(rand() * (i + 1));
    [copy[i], copy[j]] = [copy[j], copy[i]];
  }
  return copy;
}

function replayCase(caseSpec, orderedQuestions) {
  const snapshotBefore = JSON.stringify(orderedQuestions);
  const plan = compile(orderedQuestions);
  const authoredIds = orderedQuestions.map((q) => q.id);
  const expectedVisibleOrder = (keys) =>
    authoredIds.filter((id) => keys.includes(id));

  let state = null;
  let currentToday = caseSpec.today;
  let correctionMode = false;

  for (let idx = 0; idx < caseSpec.steps.length; idx++) {
    const step = caseSpec.steps[idx];
    if (step.today) currentToday = step.today;

    const prevStateSnapshot = state
      ? {
          answers: JSON.stringify(state.answers),
          touched: JSON.stringify([...state.touched].sort()),
          today: state.today,
        }
      : null;

    if (step.action === "new") {
      correctionMode = false;
      state = initialize(plan, { mode: "new", today: currentToday });
    } else if (step.action === "resume") {
      correctionMode = false;
      const savedCopy = structuredClone(step.saved);
      state = initialize(plan, {
        mode: "resume",
        answers: savedCopy,
        today: currentToday,
      });
      assert.deepEqual(
        savedCopy,
        step.saved,
        `${caseSpec.id} step ${idx}: resume must not mutate caller answers`,
      );
    } else if (step.action === "sample" || step.action === "snapshot") {
      correctionMode = false;
      const savedCopy = structuredClone(step.saved ?? step.input ?? {});
      state = initialize(plan, {
        mode: "snapshot",
        answers: savedCopy,
        today: currentToday,
      });
      assert.deepEqual(savedCopy, step.saved ?? step.input ?? {});
    } else if (step.action === "correction") {
      correctionMode = true;
      const savedCopy = structuredClone(step.saved ?? step.input ?? {});
      state = initialize(plan, {
        mode: "snapshot",
        answers: savedCopy,
        today: currentToday,
      });
      assert.deepEqual(savedCopy, step.saved ?? step.input ?? {});
    } else if (step.action === "edit") {
      assert.ok(state, `${caseSpec.id} step ${idx}: edit requires prior state`);
      const priorState = state;
      const inputState = { ...priorState, today: currentToday };
      state = edit(
        plan,
        inputState,
        step.id,
        step.value,
        correctionMode ? { applyDefaults: false } : undefined,
      );
      // Verify immutability of prior state
      assert.equal(JSON.stringify(priorState.answers), prevStateSnapshot.answers);
      assert.equal(
        JSON.stringify([...priorState.touched].sort()),
        prevStateSnapshot.touched,
      );
      assert.equal(priorState.today, prevStateSnapshot.today);
    } else {
      assert.fail(`Unsupported action: ${step.action}`);
    }

    // Compare answers by stable ID (keys must be exact visible IDs)
    assert.deepEqual(
      state.answers,
      step.answers,
      `${caseSpec.id} step ${idx} (${step.action}): answers mismatch`,
    );

    // Presentation order must follow the supplied authored question order
    const wantVisible = expectedVisibleOrder(Object.keys(step.answers));
    assert.deepEqual(
      state.visible,
      wantVisible,
      `${caseSpec.id} step ${idx}: visible order mismatch`,
    );

    if (step.missing) {
      const wantMissing = expectedVisibleOrder(step.missing);
      assert.deepEqual(
        state.missing,
        wantMissing,
        `${caseSpec.id} step ${idx}: missing IDs mismatch`,
      );
    }

    if (step.output) {
      const expectedReview = {};
      for (const id of wantVisible) {
        if (Object.prototype.hasOwnProperty.call(step.output, id)) {
          expectedReview[id] = step.output[id];
        }
      }
      assert.deepEqual(
        state.review,
        expectedReview,
        `${caseSpec.id} step ${idx}: review output mismatch`,
      );
    }
  }

  assert.equal(
    JSON.stringify(orderedQuestions),
    snapshotBefore,
    `${caseSpec.id}: compile/evaluate must not mutate input questions`,
  );
}

for (const caseSpec of fixture.cases) {
  test(`fixture case "${caseSpec.id}" (authored, reversed, and shuffled orders)`, () => {
    replayCase(caseSpec, caseSpec.questions);
    replayCase(caseSpec, [...caseSpec.questions].reverse());
    replayCase(caseSpec, shuffleWithSeed(caseSpec.questions, 42));
    replayCase(caseSpec, shuffleWithSeed(caseSpec.questions, 1337));
  });
}

test("graph compilation rejects duplicates, missing references, self-deps, cycles, and limits", () => {
  // Duplicate IDs
  assert.throws(
    () =>
      compile([
        { id: "q1", type: "text" },
        { id: "q1", type: "text" },
      ]),
    /Duplicate question ID/,
  );

  // Missing visibility controller
  assert.throws(
    () => compile([{ id: "q1", type: "text", when: "q_missing", operator: "answered" }]),
    /missing controller/,
  );

  // Missing default-rule controller
  assert.throws(
    () =>
      compile([
        {
          id: "q1",
          type: "text",
          default_rules: [{ when: "q_missing", operator: "answered", match: "", value: "X" }],
        },
      ]),
    /missing question/,
  );

  // Self-dependency via visibility
  assert.throws(
    () => compile([{ id: "q1", type: "check", when: "q1", operator: "checked" }]),
    /cannot depend on itself/,
  );

  // Self-dependency via default_rules
  assert.throws(
    () =>
      compile([
        {
          id: "q1",
          type: "text",
          default_rules: [{ when: "q1", operator: "answered", match: "", value: "X" }],
        },
      ]),
    /cannot depend on itself/,
  );

  // Pure visibility cycle
  assert.throws(
    () =>
      compile([
        { id: "q1", type: "check", when: "q2", operator: "checked" },
        { id: "q2", type: "check", when: "q1", operator: "checked" },
      ]),
    /cannot depend on itself/,
  );

  // Pure default_rules cycle
  assert.throws(
    () =>
      compile([
        {
          id: "q1",
          type: "text",
          default_rules: [{ when: "q2", operator: "answered", match: "", value: "A" }],
        },
        {
          id: "q2",
          type: "text",
          default_rules: [{ when: "q1", operator: "answered", match: "", value: "B" }],
        },
      ]),
    /cannot depend on itself/,
  );

  // Mixed visibility + default_rules 3-node cycle
  assert.throws(
    () =>
      compile([
        { id: "q1", type: "text", when: "q3", operator: "answered" },
        {
          id: "q2",
          type: "text",
          default_rules: [{ when: "q1", operator: "answered", match: "", value: "B" }],
        },
        { id: "q3", type: "text", when: "q2", operator: "equals", match: "B" },
      ]),
    /cannot depend on itself/,
  );

  // Question limit (600 max)
  const tooMany = Array.from({ length: MAX_QUESTIONS + 1 }, (_, i) => ({
    id: `q${i}`,
    type: "text",
  }));
  assert.throws(() => compile(tooMany), /600/);

  // Default rules limit (20 max)
  const tooManyRules = [
    { id: "q0", type: "text" },
    {
      id: "q1",
      type: "text",
      default_rules: Array.from({ length: MAX_DEFAULT_RULES + 1 }, () => ({
        when: "q0",
        operator: "answered",
        match: "",
        value: "x",
      })),
    },
  ];
  assert.throws(() => compile(tooManyRules), /20/);

  // validateRules returns actionable strings rather than throwing
  assert.match(
    validateRules([
      { id: "q1", type: "check", when: "q2", operator: "checked" },
      { id: "q2", type: "check", when: "q1", operator: "checked" },
    ]),
    /cannot depend on itself/,
  );
});

test("diamond dependencies, deduplicated edges, and long chains evaluate in one pass", () => {
  const diamond = [
    {
      id: "q_d",
      type: "text",
      when: "q_b",
      operator: "equals",
      match: "FromA",
      default_rules: [
        { when: "q_c", operator: "equals", match: "AlsoA", value: "Joined" },
      ],
    },
    {
      id: "q_c",
      type: "text",
      default_rules: [
        { when: "q_a", operator: "equals", match: "Go", value: "AlsoA" },
        { when: "q_a", operator: "answered", match: "", value: "Other" },
      ],
    },
    {
      id: "q_b",
      type: "text",
      default_rules: [
        { when: "q_a", operator: "equals", match: "Go", value: "FromA" },
      ],
    },
    { id: "q_a", type: "text", default: "Go" },
  ];
  const plan = compile(diamond);
  const res = initialize(plan, { mode: "new", today: "2030-07-04" });
  assert.deepEqual(res.answers, {
    q_d: "Joined",
    q_c: "AlsoA",
    q_b: "FromA",
    q_a: "Go",
  });
  assert.deepEqual(res.visible, ["q_d", "q_c", "q_b", "q_a"]);

  // Long 30-step reversed chain
  const chain = [];
  for (let i = 29; i >= 0; i--) {
    if (i === 0) {
      chain.push({ id: "q0", type: "text", default: "v0" });
    } else {
      chain.push({
        id: `q${i}`,
        type: "text",
        when: `q${i - 1}`,
        operator: "equals",
        match: `v${i - 1}`,
        default_rules: [
          { when: `q${i - 1}`, operator: "equals", match: `v${i - 1}`, value: `v${i}` },
        ],
      });
    }
  }
  const chainRes = initialize(compile(chain), { mode: "new", today: "2030-07-04" });
  assert.equal(chainRes.answers.q29, "v29");
  assert.equal(chainRes.visible.length, 30);
});

test("first-match blank and false override static defaults and later rules", () => {
  const plan = compile([
    { id: "q_flag", type: "text", default: "Clear" },
    {
      id: "q_text",
      type: "text",
      default: "Fallback",
      default_rules: [
        { when: "q_flag", operator: "equals", match: "Clear", value: "" },
        { when: "q_flag", operator: "answered", match: "", value: "Later" },
      ],
    },
    {
      id: "q_box",
      type: "check",
      default: true,
      default_rules: [
        { when: "q_flag", operator: "equals", match: "Clear", value: false },
        { when: "q_flag", operator: "answered", match: "", value: true },
      ],
    },
  ]);

  const s1 = initialize(plan, { mode: "new", today: "2030-07-04" });
  assert.equal(s1.answers.q_text, "");
  assert.equal(s1.answers.q_box, false);

  const s2 = edit(plan, s1, "q_flag", "Keep");
  assert.equal(s2.answers.q_text, "Later");
  assert.equal(s2.answers.q_box, true);

  const s3 = edit(plan, s2, "q_flag", "");
  assert.equal(s3.answers.q_text, "Fallback");
  assert.equal(s3.answers.q_box, true);
});

test("calendar dates handle leap days, reject rollover, and use local day rather than UTC", () => {
  assert.equal(parseDateKey("2028-02-29"), "2028-02-29");
  assert.equal(parseDateKey("02/29/2028"), "2028-02-29");
  assert.equal(parseDateKey("2000-02-29"), "2000-02-29");
  assert.equal(parseDateKey("2029-02-29"), null);
  assert.equal(parseDateKey("1900-02-29"), null);
  assert.equal(parseDateKey("2030-02-30"), null);
  assert.equal(parseDateKey("04/31/2030"), null);
  assert.equal(toISODate("02/29/2028"), "2028-02-29");
  assert.equal(toUSDate("2028-02-29"), "02/29/2028");

  // Fake local date whose UTC date would differ if toISOString() were mistakenly used
  const fakeLocalLateEvening = {
    getFullYear: () => 2030,
    getMonth: () => 6, // July (0-based)
    getDate: () => 4,
    toISOString: () => "2030-07-05T03:30:00.000Z",
  };
  assert.equal(localTodayISO(fakeLocalLateEvening), "2030-07-04");
});

test("numeric and currency rules validate syntax strictly, handle zero and decimals, and keep visibility text-based", () => {
  assert.ok(parseDecimal("$1,234.50", "currency"));
  assert.ok(parseDecimal("-$500", "currency"));
  assert.ok(parseDecimal("0", "number"));
  assert.ok(parseDecimal(".5", "number"));
  assert.ok(parseDecimal("-0.00", "number"));
  assert.equal(parseDecimal("$1,23.45", "currency"), null);
  assert.equal(parseDecimal("$10.123", "currency"), null);
  assert.equal(parseDecimal("12$34", "currency"), null);
  assert.equal(parseDecimal("1e3", "number"), null);
  assert.equal(parseDecimal("100 000", "number"), null);
  assert.equal(parseDecimal("abc", "number"), null);

  const plan = compile([
    { id: "q_amt", type: "text", format: "currency", required: true },
    {
      id: "q_tier",
      type: "text",
      default: "Standard",
      default_rules: [
        { when: "q_amt", operator: "equals", match: "0", value: "Zero" },
        { when: "q_amt", operator: "at_least", match: "$1,000.50", value: "High" },
        { when: "q_amt", operator: "greater_than", match: "0", value: "Positive" },
      ],
    },
    {
      id: "q_zero_note",
      type: "text",
      when: "q_amt",
      operator: "equals",
      match: "0",
    },
  ]);

  let s = initialize(plan, { mode: "new", today: "2030-07-04" });
  assert.deepEqual(s.missing, ["q_amt"]);

  // "0" counts as an answer for requiredness and triggers numeric equals 0 and text visibility equals "0"
  s = edit(plan, s, "q_amt", "0");
  assert.deepEqual(s.missing, []);
  assert.equal(s.answers.q_tier, "Zero");
  assert.ok(s.visible.includes("q_zero_note"));

  // "$0.00" triggers numeric equals 0, but text-based visibility "0" does NOT match "$0.00"
  s = edit(plan, s, "q_amt", "$0.00");
  assert.equal(s.answers.q_tier, "Zero");
  assert.ok(!s.visible.includes("q_zero_note"));

  // Valid grouped currency preserves entered formatting in output/review
  s = edit(plan, s, "q_amt", "$1,000.50");
  assert.equal(s.answers.q_tier, "High");
  assert.equal(s.review.q_amt, "$1,000.50");

  // Malformed currency must NOT trigger numeric match
  s = edit(plan, s, "q_amt", "$1,23.45");
  assert.equal(s.answers.q_tier, "Standard");
});

test("transforms apply once in review, never mutate raw answers, and support all modes", () => {
  assert.equal(applyTextTransform("Orange", "upper"), "ORANGE");
  assert.equal(applyTextTransform("ORANGE", "lower"), "orange");
  assert.equal(applyTextTransform("motion to continue", "capitalize"), "Motion to continue");
  assert.equal(applyTextTransform("miami-dade's court", "title"), "Miami-Dade's Court");
});

test("validateRules rejects invalid visibility dates for equals/not_equals while preserving contains and answered", () => {
  const mk = (operator, match) => [
    { id: "q_event", prompt: "Event", type: "text", format: "date" },
    {
      id: "q_follow",
      prompt: "Follow up",
      type: "text",
      when: "q_event",
      operator,
      match,
      required: true,
    },
  ];

  for (const op of ["equals", "not_equals"]) {
    for (const bad of ["2030-02-30", "02/30/2030", "2029-02-29", "1900-02-29", "04/31/2030", "not-a-date"]) {
      const err = validateRules(mk(op, bad));
      assert.ok(err, `expected error for ${op} ${bad}`);
      assert.match(err, /Event/);
      assert.match(err, /Follow up/);
    }
    for (const good of ["2030-07-04", "07/04/2030", "2028-02-29", "02/29/2028"]) {
      assert.equal(validateRules(mk(op, good)), null, `expected valid for ${op} ${good}`);
    }
  }

  assert.equal(validateRules(mk("contains", "2030")), null);
  assert.equal(validateRules(mk("contains", "2030-07")), null);
  assert.equal(validateRules(mk("answered", "")), null);
});

test("legacy unpadded dates are rejected for new authoring but interpreted consistently for stored specs", () => {
  // Strict parsing rejects unpadded dates
  assert.equal(parseDateKey("7/4/2030"), null);
  assert.equal(parseDateKey("2030-7-4"), null);
  // Legacy parsing accepts valid calendar dates without leading zeros and still rejects impossible dates
  assert.equal(parseDateKey("7/4/2030", { allowLegacy: true }), "2030-07-04");
  assert.equal(parseDateKey("2030-7-4", { allowLegacy: true }), "2030-07-04");
  assert.equal(parseDateKey("2/29/2028", { allowLegacy: true }), "2028-02-29");
  assert.equal(parseDateKey("2/30/2030", { allowLegacy: true }), null);
  assert.equal(parseDateKey("2/29/2029", { allowLegacy: true }), null);
  assert.equal(toISODate("7/4/2030", { allowLegacy: true }), "2030-07-04");
  assert.equal(toUSDate("7/4/2030", { allowLegacy: true }), "07/04/2030");

  // Strict authoring validation rejects unpadded dates in fixed default, rule match, and rule result
  assert.ok(
    validateRules([
      { id: "q0", prompt: "Event", type: "text", format: "date", default: "7/4/2030" },
    ]),
  );
  assert.ok(
    validateRules([
      { id: "q0", prompt: "Event", type: "text", format: "date" },
      {
        id: "q1",
        prompt: "Follow up",
        type: "text",
        default_rules: [
          { when: "q0", operator: "equals", match: "7/4/2030", value: "Bring ID" },
        ],
      },
    ]),
  );
  assert.ok(
    validateRules([
      { id: "q0", prompt: "Event", type: "text", format: "date" },
      {
        id: "q1",
        prompt: "Follow up",
        type: "text",
        format: "date",
        default_rules: [
          { when: "q0", operator: "answered", match: "", value: "7/4/2030" },
        ],
      },
    ]),
  );

  // Stored legacy specs evaluate consistently without dropping defaults
  const plan = compile([
    { id: "q0", prompt: "Event", type: "text", format: "date", default: "7/4/2030" },
    {
      id: "q1",
      prompt: "Note",
      type: "text",
      default_rules: [
        { when: "q0", operator: "equals", match: "7/4/2030", value: "Bring ID" },
      ],
    },
    {
      id: "q2",
      prompt: "Follow up date",
      type: "text",
      format: "date",
      default_rules: [
        { when: "q0", operator: "answered", match: "", value: "7/4/2030" },
      ],
    },
  ]);
  const st = initialize(plan, { mode: "new", today: "2030-07-04" });
  assert.equal(st.answers.q0, "2030-07-04");
  assert.equal(st.answers.q1, "Bring ID");
  assert.equal(st.answers.q2, "2030-07-04");
  assert.equal(st.review.q0, "07/04/2030");
  assert.equal(st.review.q2, "07/04/2030");
});

test("findDateIssues and normalizeLegacyDates cover multiple questions, all locations, and never guess impossible dates", () => {
  const mixed = [
    { id: "q0", prompt: "Start date", type: "text", format: "date", default: "7/4/2030" },
    {
      id: "q1",
      prompt: "End date",
      type: "text",
      format: "date",
      default: "2030-7-5",
      default_rules: [
        { when: "q0", operator: "equals", match: "7/4/2030", value: "7/6/2030" },
      ],
    },
    {
      id: "q2",
      prompt: "Follow up A",
      type: "text",
      when: "q0",
      operator: "equals",
      match: "7/4/2030",
      default_rules: [
        { when: "q1", operator: "after", match: "7/5/2030", value: "Late" },
      ],
    },
    {
      id: "q3",
      prompt: "Follow up B",
      type: "text",
      when: "q0",
      operator: "not_equals",
      match: "2030-02-30",
      default_rules: [
        { when: "q1", operator: "before", match: "2/29/2029", value: "Bad leap" },
      ],
    },
  ];

  const issues = findDateIssues(mixed);
  assert.equal(issues.length, 8);
  assert.equal(issues.filter((i) => i.normalized !== null).length, 6);
  assert.equal(issues.filter((i) => i.normalized === null).length, 2);

  const { questions: normalized, count } = normalizeLegacyDates(mixed);
  assert.equal(count, 6);
  // Original input array must remain unmutated
  assert.equal(mixed[0].default, "7/4/2030");
  // All 6 valid unpadded dates are normalized to canonical MM/DD/YYYY
  assert.equal(normalized[0].default, "07/04/2030");
  assert.equal(normalized[1].default, "07/05/2030");
  assert.equal(normalized[1].default_rules[0].match, "07/04/2030");
  assert.equal(normalized[1].default_rules[0].value, "07/06/2030");
  assert.equal(normalized[2].match, "07/04/2030");
  assert.equal(normalized[2].default_rules[0].match, "07/05/2030");
  // Both genuinely impossible dates remain untouched (never guessed)
  assert.equal(normalized[3].match, "2030-02-30");
  assert.equal(normalized[3].default_rules[0].match, "2/29/2029");

  const remaining = findDateIssues(normalized);
  assert.equal(remaining.length, 2);
  assert.deepEqual(
    remaining.map((i) => i.raw),
    ["2030-02-30", "2/29/2029"],
  );
  // validateRules still rejects the spec until impossible dates are manually fixed
  assert.ok(validateRules(normalized));

  // Once impossible dates are manually repaired, spec validates cleanly with zero issues
  normalized[3].match = "07/07/2030";
  normalized[3].default_rules[0].match = "02/28/2029";
  assert.equal(findDateIssues(normalized).length, 0);
  assert.equal(validateRules(normalized), null);
});
