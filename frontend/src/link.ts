import type { Source } from "./types";

export type LinkResult =
  { ok: true; link: string } | { ok: false; message: string };

const OWNER = /^[A-Za-z0-9][A-Za-z0-9_-]{0,38}$/;
const REPO = /^[A-Za-z0-9._-]{1,100}$/;
// eslint-disable-next-line no-control-regex -- rejecting control characters is the point
const FORBIDDEN = /[\u0000-\u0020\u007f\\]/;
// eslint-disable-next-line no-control-regex -- same reason
const FORBIDDEN_IN_PART = /[\u0000-\u001f\u007f/\\]/;
const MAX_LENGTH = 2000;

const fail = (message: string): LinkResult => ({ ok: false, message });

/**
 * Quick feedback for the person typing. The backend validates again and has
 * the last word; this follows the same rules (repository, branch or folder).
 */
export function parseSkillLink(input: string): LinkResult {
  let text = input.trim();
  if (!text) return fail("Paste the GitHub link of a skill first.");
  if (/^github\.com\//i.test(text)) text = `https://${text}`;

  const invalid = fail(
    "Use a link like https://github.com/owner/repo, or a folder inside it.",
  );
  if (text.length > MAX_LENGTH || FORBIDDEN.test(text)) return invalid;

  // Read the raw text: new URL() would hide "..", ports and credentials.
  const match = /^(https?):\/\/([^/?#]*)([^?#]*)/i.exec(text);
  if (!match) return invalid;
  const [, scheme = "", host = "", path = ""] = match;
  if (host.toLowerCase() !== "github.com") {
    return fail("Only github.com links can be checked.");
  }
  if (scheme.toLowerCase() !== "https") {
    return fail("The link must start with https://.");
  }

  const raw = path.replace(/^\//, "").replace(/\/$/, "").split("/");
  let parts: string[];
  try {
    parts = raw.map(decodeURIComponent);
  } catch {
    return invalid;
  }
  if (
    parts.some(
      (p) => !p || p === "." || p === ".." || FORBIDDEN_IN_PART.test(p),
    )
  ) {
    return parts.length === 1 || (parts.length === 2 && !parts[1])
      ? fail("The link needs an owner and a repository: github.com/owner/repo.")
      : invalid;
  }

  const [owner = "", repoPart, kind] = parts;
  if (!repoPart) {
    return fail(
      "The link needs an owner and a repository: github.com/owner/repo.",
    );
  }
  if (kind === "blob") {
    return fail(
      "That link points to one file. Use the link of the skill's folder.",
    );
  }
  if (kind !== undefined && (kind !== "tree" || parts.length < 4))
    return invalid;

  const repo = repoPart.replace(/\.git$/, "");
  if (!OWNER.test(owner) || !REPO.test(repo) || repo === "." || repo === "..") {
    return invalid;
  }
  return {
    ok: true,
    link: ["https://github.com", owner, repo, ...raw.slice(2)].join("/"),
  };
}

const COMMIT = /^[0-9a-f]{40}$/;

/**
 * The folder at the commit that was checked, on GitHub. SkillGap also takes it
 * as the link of a skill. null unless it leads exactly there, because the parts
 * come from an answer and the page links to the result.
 */
export function versionLink(source: Source): string | null {
  const { owner, repo, folder, commit } = source;
  if (!OWNER.test(owner) || !REPO.test(repo) || !COMMIT.test(commit)) {
    return null;
  }
  const path = [owner, repo, "tree", commit];
  if (folder) path.push(...folder.split("/"));
  try {
    const link = `https://github.com/${path.map(encodeURIComponent).join("/")}`;
    const parsed = parseSkillLink(link);
    return parsed.ok && parsed.link === link ? link : null;
  } catch {
    return null; // half of a character can't be encoded
  }
}

const HASH = /^(.*-g)?[0-9a-f]{4,40}$/i; // "-g": git also takes v1.0-2-g<hash>

/** What to say of the origin of a checked commit, or null if nothing is wrong. */
export function originDoubt(
  source: Source | null,
  link: string,
): { repository: string; found: "not_found" | "unknown" } | null {
  const parsed = parseSkillLink(link);
  if (!parsed.ok) return null;
  // https: "" github.com owner repo tree branch folder
  const [, , , owner, repo, , ref = "", next] = parsed.link.split("/");
  const repository = `${owner}/${repo}`;
  const origin = source?.commit_origin;
  if (origin === "repository") return null;
  if (origin) return { repository, found: origin };
  // An older API does not say it, so a link that names a commit was not checked.
  const named = decodeURIComponent(ref);
  const isCommit =
    HASH.test(named) || (/^(refs|pull)$/i.test(named) && next !== undefined);
  return isCommit ? { repository, found: "unknown" } : null;
}

/** The last part of a link, to name a skill before its report arrives. */
export function skillName(link: string): string {
  const parsed = parseSkillLink(link);
  if (!parsed.ok) return "Unknown skill";
  // https: "" github.com owner repo tree branch folder
  const parts = parsed.link.split("/");
  // A branch or a commit is not the name of a skill.
  const name = parts.length === 7 ? parts[4] : parts.pop();
  return decodeURIComponent(name ?? "");
}

/** Whether a link has no folder: only the repository, or one of its branches. */
export function isWholeRepository(link: string): boolean {
  const parsed = parseSkillLink(link);
  // https: "" github.com owner repo tree branch folder
  return parsed.ok && parsed.link.split("/").length <= 7;
}
