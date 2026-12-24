import type { FailureKind } from "./analyze";

interface FailureCopy {
  title: string;
  message: string;
  retry: boolean;
}

export const FAILURES: Record<FailureKind, FailureCopy> = {
  not_connected: {
    title: "Live analysis isn't connected yet",
    message:
      "The link looks right, but this version can't read it. Only the examples work for now.",
    retry: false,
  },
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
  rate_limited: {
    title: "GitHub needs a break",
    message:
      "Too many skills were checked in a short time. Wait a few minutes and try again.",
    retry: true,
  },
  network: {
    title: "The connection failed",
    message: "SkillGap couldn't finish reading the skill. Try again.",
    retry: true,
  },
  failed: {
    title: "The check did not finish",
    message: "Something went wrong on our side. Try again.",
    retry: true,
  },
};
