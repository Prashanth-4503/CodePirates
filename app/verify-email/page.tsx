import type { Metadata } from "next";
import { EmailVerification } from "../../components/email-verification";

export const metadata: Metadata = { title: "Confirm your email · ProofLoop" };

export default function Page() {
  return <EmailVerification />;
}
