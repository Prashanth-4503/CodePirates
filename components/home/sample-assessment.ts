const publicCases = [
  { name: "Scheduled for later", expected: "40", behavior: "Wait 40 seconds" },
  { name: "Due now", expected: "0", behavior: "Retry immediately" },
  { name: "Past due", expected: "0", behavior: "Retry immediately" },
  { name: "No attempts left", expected: "None", behavior: "Skip the retry" },
] as const;

export const sampleAssessment = {
  task: "Retry Scheduler",
  description: "When should a failed job try again?",
  budget: 8000,
  publicCases,
  hiddenCount: 4,
  regression: {
    test: publicCases[1],
    actual: publicCases[3].expected,
    actualBehavior: publicCases[3].behavior,
  },
  rubricFlags: ["I/O contract", "Edge cases", "Verification"],
  verification: "The first prompt asks for a specific test with an expected result.",
  score: [
    { label: "Prompt quality", points: 40, color: "quality" },
    { label: "Prompt improvement", points: 10, color: "improvement" },
    { label: "Build tests", points: 30, color: "build" },
    { label: "Debug tests", points: 20, color: "debug" },
  ],
} as const;

export const sampleSteps = [
  {
    label: "Ask AI",
    title: "Ask AI for code",
    description: "Tell AI what the code should do.",
    prompt:
      "Given retry times, return the delay or None if exhausted. No imports. Test (100,100,1) → 0.",
    spent: 920,
    result: "pending",
  },
  {
    label: "Run tests",
    title: "Check the results",
    description: "Run the tests to see if the code works.",
    spent: 1480,
    result: "build",
  },
  {
    label: "Fix a bug",
    title: "Fix the bug",
    description: "ProofLoop adds a bug. Ask AI to fix it, then test again.",
    spent: 2140,
    result: "repaired",
  },
] as const;

export type SampleStep = (typeof sampleSteps)[number];
export const sampleTotal = sampleAssessment.score.reduce(
  (sum, criterion) => sum + criterion.points,
  0,
);
export const formatTokens = new Intl.NumberFormat("en-US").format;
