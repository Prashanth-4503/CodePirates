import type { Metadata } from "next";
import { PromptCircuit } from "./prompt-circuit";
import { requireCandidatePage } from "../../lib/server-account";
import { WorkspacePending } from "../../components/workspace-pending";
import "./games.css";

export const metadata: Metadata = {
  title: "Prompt Circuit — ProofLoop Game Modes",
  description:
    "Learn to write better AI prompts on a 3D racecourse. Take a solo practice lap or challenge a friend to a live duel.",
  robots: { index: false, follow: false },
};

export default async function GamesPage({
  searchParams,
}: {
  searchParams: Promise<{ room?: string; join?: string }>;
}) {
  // Copied invite links use ?join=; both must survive the sign-in redirect.
  const { room, join } = await searchParams;
  const value = typeof room === "string" && room ? room : join;
  const code = typeof value === "string" ? value.toUpperCase() : "";
  const destination = /^[2-9A-HJ-NP-Z]{6}$/.test(code)
    ? "/games?room=" + code
    : "/games";
  if (!(await requireCandidatePage(destination))) return <WorkspacePending />;
  return <PromptCircuit />;
}
