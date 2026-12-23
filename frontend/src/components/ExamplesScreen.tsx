import { useEffect } from "react";
import { EXAMPLES } from "../examples";
import { VERDICTS } from "../report";
import { reportHref } from "../route";
import { Pieces } from "./Pieces";

export function ExamplesScreen() {
  useEffect(() => {
    document.title = "Examples | SkillGap";
  }, []);

  return (
    <div className="examples wrap">
      <h1>Four examples, one for each result</h1>
      <p className="lead">
        We made up these skills to show how a report reads. They are not real
        projects.
      </p>
      <ul>
        {EXAMPLES.map(({ link, report }) => (
          <li key={link}>
            <a href={reportHref(link)}>
              <span className={`swatch v-${report.verdict}`}>
                <Pieces verdict={report.verdict} />
              </span>
              <span className="example-name">
                <strong>{report.skill}</strong>
                <span>{report.promise.summary}</span>
              </span>
              <span className="example-verdict">
                {VERDICTS[report.verdict].title}
              </span>
            </a>
          </li>
        ))}
      </ul>
    </div>
  );
}
