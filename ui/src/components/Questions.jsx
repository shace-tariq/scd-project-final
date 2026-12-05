import { useState } from "react";

export default function Questions({ questions, onSubmit, busy }) {
  const [answers, setAnswers] = useState({});
  if (!questions || questions.length === 0) return null;
  return (
    <form
      className="questions"
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit(answers);
      }}
    >
      <h3>A few questions first</h3>
      {questions.map((q) => (
        <label key={q}>
          {q}
          <input value={answers[q] || ""} onChange={(e) => setAnswers({ ...answers, [q]: e.target.value })} />
        </label>
      ))}
      <button disabled={busy} type="submit">Continue</button>
    </form>
  );
}
