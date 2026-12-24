import { useEffect, useRef, useState } from "react";
import { versionLink, type originDoubt } from "../link";
import { revealHidden } from "../report";
import { addressOf, reportHref } from "../route";
import type { Source } from "../types";

const SHORT_COMMIT = 7; // as GitHub shows it

type Doubt = NonNullable<ReturnType<typeof originDoubt>>;

/** At the top of the report, by the name of the skill. It accuses nobody. */
export function OriginWarning({ repository, found }: Doubt) {
  return (
    <p className="origin">
      <strong>
        {found === "not_found"
          ? `This version may not be from ${repository}.`
          : `We could not check if this version is from ${repository}.`}
      </strong>{" "}
      {found === "not_found"
        ? "We did not find it in the main branch."
        : "GitHub can also show other people’s copies at this address."}
    </p>
  );
}

/** Why, with what is known and what is not. */
function OriginReason({ repository, found }: Doubt) {
  return (
    <p>
      {found === "not_found"
        ? `SkillGap did not find this commit in the main branch of ${repository}, or as the latest one of another branch or a tag. It can be an older commit of another branch, or come from a fork or a pull request.`
        : `SkillGap could not check if this commit is in ${repository}. It can also come from a fork or a pull request.`}{" "}
      GitHub shows those at the same address, even if the owners never accepted
      them.
    </p>
  );
}

/** What was checked, and a link to send. Nothing if the API did not say it. */
export function Version({
  source,
  example,
  doubt,
}: {
  source: Source | null;
  example: string | null; // the address of a made-up example in this site
  doubt: Doubt | null;
}) {
  if (example) {
    return (
      <section className="version" aria-labelledby="version">
        <div>
          <h2 id="version">This example is made up</h2>
          <p>No real skill was checked, so there is no version to show.</p>
        </div>
        <CopyLink href={example} name="Copy example link" />
      </section>
    );
  }
  const link = source && versionLink(source);
  if (!link) return null;
  const { owner, repo, folder, commit } = source;
  return (
    <section className="version" aria-labelledby="version">
      <div>
        <h2 id="version">This result is only for one version</h2>
        <p className="link">
          {revealHidden([owner, repo, folder].filter(Boolean).join("/"))}
        </p>
        {doubt && <OriginReason {...doubt} />}
        <p>
          SkillGap checked{" "}
          <a href={link} target="_blank" rel="noopener noreferrer">
            commit {commit.slice(0, SHORT_COMMIT)} on GitHub
            <span className="sr-only"> (opens in a new tab)</span>
          </a>
          . The skill can change later, so check it again for a newer version.
        </p>
      </div>
      <CopyLink href={reportHref(link)} name="Copy report link">
        The link always checks this same version. If SkillGap has to run the
        check again, the AI&rsquo;s part can come out a little different.
      </CopyLink>
    </section>
  );
}

function CopyLink({
  href,
  name,
  children,
}: {
  href: string;
  name: string;
  children?: string;
}) {
  const [state, setState] = useState<"ready" | "copied" | "refused">("ready");
  const field = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (state !== "refused") return;
    field.current?.focus();
    field.current?.select();
  }, [state]);

  async function copy() {
    setState("ready"); // so that a second "Copied" is read out too
    try {
      await navigator.clipboard.writeText(addressOf(href));
      setState("copied");
    } catch {
      setState("refused"); // not allowed, or not there without https
    }
  }

  return (
    <div className="copy">
      <button type="button" className="button" onClick={() => void copy()}>
        {name}
      </button>
      <p className="copied" role="status">
        {state === "copied" && "Copied"}
        {state === "refused" &&
          "Your browser did not let SkillGap copy it. Copy this link by hand:"}
      </p>
      {state === "refused" && (
        <input
          ref={field}
          readOnly
          aria-label="Link to copy"
          value={addressOf(href)}
        />
      )}
      {children && <p>{children}</p>}
    </div>
  );
}
