export type FlowStep = {
  id: string;
  label: string;
  detail?: string;
  branch?: { question: string; yes: string; no: string };  // a decision: the yes and no outcomes, in words
  code?: string[];                                          // the files where the step happens (paths only)
};

function Arrow() {
  return <svg className="flow__arrow" viewBox="0 0 24 24" width="24" height="24" aria-hidden="true" focusable="false"
    fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M12 4v15M6 13.5l6 6 6-6" />
  </svg>;
}

/** A flow as a numbered list of boxes with a down arrow between them. The list is the accessible version: the arrows
 *  are decoration, and a decision says its question and both outcomes in words. */
export default function Flow({ id, title, steps }: { id: string; title: string; steps: FlowStep[] }) {
  return <figure className="flow-figure" aria-labelledby={`${id}-title`}>
    <figcaption id={`${id}-title`}>{title}</figcaption>
    <ol className="flow">
      {steps.map((step, index) => <li key={step.id} className={`flow__step${step.branch ? " flow__step--decision" : ""}`}>
        <div className="flow__box">
          <span className="flow__n" aria-hidden="true">{index + 1}</span>
          <div className="flow__body">
            {step.branch ? <>
              <p className="flow__label"><span className="flow__tag">Decision</span> <strong>{step.branch.question}</strong></p>
              <p className="flow__outcome"><strong>If yes:</strong> {step.branch.yes}.</p>
              <p className="flow__outcome"><strong>If no:</strong> {step.branch.no}.</p>
            </> : <p className="flow__label">{step.label}</p>}
            {step.detail && <p className="flow__detail">{step.detail}</p>}
            {step.code && step.code.length > 0 && <p className="flow__code"><span>In the code:</span>{" "}
              {step.code.map(path => <code key={path}>{path}</code>)}</p>}
          </div>
        </div>
        {index < steps.length - 1 && <Arrow />}
      </li>)}
    </ol>
  </figure>;
}
