import type { FailureKind } from "./analyze";

interface FailureCopy {
  title: string;
  message: string;
  retry: boolean;
}

export const FAILURES: Record<FailureKind, FailureCopy> = {
  invalid_link: {
    title: "This link can't be checked",
    message:
      "Use a link like https://github.com/owner/repo, or a folder inside it.",
    retry: false,
  },
  not_found: {
    title: "Skill not found",
    message:
      "The repository, branch or folder doesn't exist, or it is private. Check the link.",
    retry: false,
  },
  too_large: {
    title: "This repository is too big",
    message:
      "SkillGap can't read all of it. The limit counts the whole repository, even when the skill is one folder.",
    retry: false,
  },
  // The server's message says who set the limit: GitHub's or the one per visitor.
  rate_limited: {
    title: "Too many checks for now",
    message:
      "Too many skills were checked in a short time. Wait a few minutes and try again.",
    retry: true,
  },
  network: {
    title: "The connection failed",
    message: "SkillGap couldn't read the skill from GitHub. Try again.",
    retry: true,
  },
  busy: {
    title: "SkillGap is busy",
    message: "It is checking other skills right now. Try again in a minute.",
    retry: true,
  },
  unreachable: {
    title: "SkillGap's server did not answer",
    message:
      "This says nothing about the skill. Try again in a minute. The examples work without it.",
    retry: true,
  },
  failed: {
    title: "The check did not finish",
    message: "Something went wrong on our side. Try again.",
    retry: true,
  },
};
