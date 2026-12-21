import {
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useNavigate, useParams } from "react-router-dom";

import { TEST_API_URL } from "../../hooks/api";
import { getResultDetails } from "../../hooks/resultService";

import "../../styles/TestResultPage.css";
import { MathText } from "../../components/MathText";

/** The text of option A-D of a reviewed question, or "" when the letter has no stored option. */
function optionText(q: { option_a: string | null; option_b: string | null; option_c: string | null; option_d: string | null }, letter: string): string {
  const key = `option_${letter.toLowerCase()}` as "option_a" | "option_b" | "option_c" | "option_d";
  return q[key] ?? "";
}

type PictureFields = { question_image?: string | null; option_a_image?: string | null; option_b_image?: string | null;
  option_c_image?: string | null; option_d_image?: string | null };

/** The picture checksum of option A-D, or null when that option is text. */
function optionImage(q: PictureFields, letter: string): string | null {
  const key = `option_${letter.toLowerCase()}_image` as keyof PictureFields;
  return q[key] ?? null;
}

/** An option as the student saw it: its picture, or its text typeset. */
function OptionShown({ q, letter, testId }: { q: PictureFields & Parameters<typeof optionText>[0]; letter: string; testId?: string }) {
  const image = optionImage(q, letter);
  const text = optionText(q, letter);
  if (!text && !(image && testId)) return null;
  return <>{text && <> — <MathText text={text} /></>}{image && testId && <> — <img className="question-image option-image" src={`${TEST_API_URL}/tests/${testId}/images/${image}`} alt={`Option ${letter} picture`} /></>}</>;
}

/** A question or solution diagram in a fixed-height box (scaled to fit, never cropped); a click opens it full size. */
function DiagramImage({ src, alt }: { src: string; alt: string }) {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    const close = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [open]);
  return (
    <>
      <button type="button" className="diagram-box" onClick={() => setOpen(true)} aria-label={`${alt}: open full size`}>
        <img src={src} alt={alt} />
      </button>
      {open && (
        <div className="diagram-lightbox" role="dialog" aria-modal="true" aria-label={alt} onClick={() => setOpen(false)}>
          <img src={src} alt={alt} />
          <span>Click anywhere or press Esc to close</span>
        </div>
      )}
    </>
  );
}

const TYPE_LABEL: Record<string, string> = { MCQ_MULTI: "MSQ", NUMERICAL: "NAT" };

/** "+4 / −1" for a question; an MSQ never loses marks, so a zero deduction reads "no negative". */
function marksScheme(q: { marks: number; negative_marks: number; question_type?: string }): string {
  const negative = q.question_type === "MCQ_MULTI" ? 0 : q.negative_marks;
  return `+${formatNumber(q.marks)} / ${negative > 0 ? `−${formatNumber(negative)}` : "no negative"}`;
}

/** Rounds to at most 2 decimals so values like 66.6666667 stay readable. */
function formatNumber(value: number): number {
  return Number.isFinite(value) ? Number(value.toFixed(2)) : 0;
}

/** Share of the marks obtained, clamped to 0-100 and safe when total is 0. */
function progressPercent(obtained: number, total: number): number {
  if (!total || total <= 0) {
    return 0;
  }

  return Math.min(Math.max((obtained / total) * 100, 0), 100);
}

interface Result {
  result_id: string;
  attempt_id: string;
  test_id: string;
  total_questions: number;
  attempted_questions: number;
  correct_answers: number;
  incorrect_answers: number;
  unanswered_questions: number;
  total_marks: number;
  obtained_marks: number;
  accuracy: number;
}

interface SubjectPerformance {
  subject: string;
  total_questions: number;
  attempted_questions: number;
  correct_answers: number;
  incorrect_answers: number;
  unanswered_questions: number;
  total_marks: number;
  obtained_marks: number;
  accuracy: number;
  status?: string | null;    // unified Global Test: PAPER, or why there was no paper for this subject
  message?: string | null;
}

interface QuestionReview {
  question_id: string;
  question_order: number;
  subject: string | null;
  question_text: string;
  option_a: string | null;
  option_b: string | null;
  option_c: string | null;
  option_d: string | null;
  selected_answer: string | null;
  correct_answer: string;
  status: "CORRECT" | "INCORRECT" | "UNANSWERED";
  marks_obtained: number;
  marks: number;
  negative_marks: number;
  image_reference: string | null;
  question_image?: string | null;
  option_a_image?: string | null;
  option_b_image?: string | null;
  option_c_image?: string | null;
  option_d_image?: string | null;
  // MSQ / NAT (once the review is open): the type, the options or number format and the key; correct_answer is then the key in
  // words ("A, C", "9.8 ± 0.05")
  question_type?: string;
  content?: { options?: { id: string; text: string | null; image?: string | null }[]; unit?: string | null } | null;
  answer_key?: { correct?: string[] } | null;
  explanation?: string | null;
  explanation_image?: string | null;
}

/** An MSQ's options with what the student chose and what was correct; a NAT's answer with its unit. */
function TypedReview({ q, testId }: { q: QuestionReview; testId?: string }) {
  if (q.question_type === "NUMERICAL") {
    const unit = q.content?.unit ? ` ${q.content.unit}` : "";
    return (
      <div className="question-review-answer-grid">
        <div className="question-answer-box"><span>Your Answer</span><strong>{q.selected_answer ? `${q.selected_answer}${unit}` : "Not Answered"}</strong></div>
        <div className="question-answer-box"><span>Accepted Answer</span><strong>{q.correct_answer}{unit}</strong></div>
        <div className="question-answer-box"><span>Marks</span><strong>{q.marks_obtained > 0 ? `+${q.marks_obtained}` : q.marks_obtained}</strong></div>
      </div>
    );
  }
  const chosen = new Set(q.selected_answer ?? "");
  const correct = new Set(q.answer_key?.correct ?? []);
  return (
    <>
      <p className="question-review-note">One or more options were correct: marks are given only for exactly the correct options.</p>
      <ul className="question-review-options">
        {(q.content?.options ?? []).map((o) => (
          <li key={o.id} className={correct.has(o.id) ? "correct-option" : chosen.has(o.id) ? "wrong-option" : undefined}>
            <strong>{o.id}.</strong>{" "}
            {o.text && <MathText text={o.text} />}
            {o.image && testId && <img className="question-image option-image" src={`${TEST_API_URL}/tests/${testId}/images/${o.image}`} alt={`Option ${o.id} picture`} />}
            {chosen.has(o.id) && <span className="question-review-tag"> · your choice</span>}
            {correct.has(o.id) && <span className="question-review-tag"> · correct</span>}
          </li>
        ))}
      </ul>
      <div className="question-review-answer-grid">
        <div className="question-answer-box"><span>Your Answer</span><strong>{q.selected_answer ? [...q.selected_answer].join(", ") : "Not Answered"}</strong></div>
        <div className="question-answer-box"><span>Correct Answer</span><strong>{q.correct_answer}</strong></div>
        <div className="question-answer-box"><span>Marks</span><strong>{q.marks_obtained > 0 ? `+${q.marks_obtained}` : q.marks_obtained}</strong></div>
      </div>
    </>
  );
}

interface ResultDetails {
  result: Result;
  subjects: SubjectPerformance[];
  questions: QuestionReview[];
  review_available?: boolean;
  review_available_at?: string | null;
}

interface Test {
  name: string;
  provider?: {
    name: string;
  };
  branch?: {
    name: string;
    city: string | null;
    state: string | null;
  };
  duration_minutes?: number;
}

export default function TestResultPage() {
  const { attemptId } = useParams();
  const navigate = useNavigate();

  const [result, setResult] = useState<Result | null>(null);
  const [test, setTest] = useState<Test | null>(null);
  const [subjects, setSubjects] = useState<SubjectPerformance[]>([]);
  const [questions, setQuestions] = useState<QuestionReview[]>([]);
  const [selectedSubject, setSelectedSubject] = useState<string | null>(
    null
  );
  const [loading, setLoading] = useState(Boolean(attemptId));
  const [reviewAvailable, setReviewAvailable] = useState(true);
  const [reviewAvailableAt, setReviewAvailableAt] = useState<string | null>(null);

  const questionReviewRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!attemptId) {
      return;
    }

    let cancelled = false;

    async function loadResult(id: string) {
      try {
        const resultDetails: ResultDetails =
          await getResultDetails(id);

        if (cancelled) {
          return;
        }

        setResult(resultDetails.result);
        setSubjects(resultDetails.subjects);
        setQuestions(resultDetails.questions);
        setSelectedSubject(null);
        setReviewAvailable(resultDetails.review_available !== false);
        setReviewAvailableAt(resultDetails.review_available_at ?? null);

        // /details resolves for any test the student is assigned to, also after its window closed.
        // A failure here only costs the title and provider, never the result itself.
        try {
          const testResponse = await fetch(
            `${TEST_API_URL}/tests/${resultDetails.result.test_id}/details`,
            {
              credentials: "include",
            }
          );

          if (testResponse.ok && !cancelled) {
            const testData: Test = await testResponse.json();
            setTest(testData);
          }
        } catch (testError) {
          console.error("Failed to load test details:", testError);
        }
      } catch (error) {
        console.error("Failed to load test performance:", error);
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }

    loadResult(attemptId);

    return () => {
      cancelled = true;
    };
  }, [attemptId]);

  useEffect(() => {
    if (!selectedSubject || !questionReviewRef.current) {
      return;
    }

    questionReviewRef.current.scrollIntoView({
      behavior: "smooth",
      block: "start",
    });
  }, [selectedSubject]);

  const percentage = useMemo(() => {
    if (!result || result.total_marks === 0) {
      return 0;
    }

    return Math.round(
      (result.obtained_marks / result.total_marks) * 100
    );
  }, [result]);

  // The ring cannot draw a negative or over-full angle, so it gets a clamped value.
  const ringPercentage = Math.min(Math.max(percentage, 0), 100);

  const selectedSubjectQuestions = useMemo(() => {
    if (!selectedSubject) {
      return [];
    }

    return questions.filter(
      (question) => question.subject === selectedSubject
    );
  }, [questions, selectedSubject]);

  const handleSubjectReview = (subject: string) => {
    if (selectedSubject === subject) {
      setSelectedSubject(null);
      return;
    }

    setSelectedSubject(subject);
  };

  if (loading) {
    return (
      <section className="test-performance-page">
        <div className="performance-loading">
          <div className="performance-loading-spinner" />
          <h2>Loading Performance...</h2>
          <p>
            Please wait while we prepare your test analysis.
          </p>
        </div>
      </section>
    );
  }

  if (!result) {
    return (
      <section className="test-performance-page">
        <div className="performance-empty">
          <div className="performance-empty-icon">!</div>
          <h2>Performance Not Found</h2>
          <p>
            We couldn't find the result for this test.
          </p>

          <button
            type="button"
            onClick={() => navigate("/results")}
          >
            Back to Results
          </button>
        </div>
      </section>
    );
  }

  return (
    <section className="test-performance-page">
      <div className="test-performance-container">

        {/* Header */}
        <div className="performance-header">
          <div>
            <span className="performance-eyebrow">
              TEST PERFORMANCE
            </span>

            <h1>{test?.name || "Test Performance"}</h1>

            <div className="performance-context">
              <span>
                {test?.provider?.name || "Provider"}
              </span>

              {test?.branch?.name && (
                <>
                  <span className="context-dot">•</span>
                  <span>{test.branch.name}</span>
                </>
              )}
            </div>
          </div>

          <button
            type="button"
            className="performance-back-button"
            onClick={() => navigate("/results")}
          >
            ← Back to Results
          </button>
        </div>

        {/* Hero */}
        <div className="performance-hero">
          <div className="performance-hero-content">
            <div>
              <span className="hero-label">FINAL SCORE</span>

              <div className="hero-score">
                {result.obtained_marks}
                <span>/ {result.total_marks}</span>
              </div>

              <p className="hero-subtitle">
                Your final score for this test
              </p>
            </div>

            <div
              className="score-ring"
              style={{
                background: `conic-gradient(
                  #2563eb ${ringPercentage * 3.6}deg,
                  #e2e8f0 ${ringPercentage * 3.6}deg
                )`,
              }}
            >
              <div className="score-ring-inner">
                <strong>{percentage}%</strong>
                <span>Score</span>
              </div>
            </div>

            <div className="completion-badge">
              <span>✓</span>
              Completed
            </div>
          </div>
        </div>

        {/* Summary Cards */}
        <div className="performance-summary-grid">

          <div className="performance-stat-card correct">
            <div className="stat-icon">✓</div>
            <div>
              <span>Correct</span>
              <strong>{result.correct_answers}</strong>
            </div>
          </div>

          <div className="performance-stat-card incorrect">
            <div className="stat-icon">×</div>
            <div>
              <span>Incorrect</span>
              <strong>{result.incorrect_answers}</strong>
            </div>
          </div>

          <div className="performance-stat-card unanswered">
            <div className="stat-icon">—</div>
            <div>
              <span>Unanswered</span>
              <strong>{result.unanswered_questions}</strong>
            </div>
          </div>

          <div className="performance-stat-card accuracy">
            <div className="stat-icon">%</div>
            <div>
              <span>Accuracy</span>
              <strong>{formatNumber(result.accuracy)}%</strong>
            </div>
          </div>

        </div>

        {/* Attempt Overview */}
        <div className="performance-card attempt-overview-card">
          <div className="performance-card-header">
            <div>
              <span className="card-eyebrow">OVERVIEW</span>
              <h2>Attempt Summary</h2>
            </div>
          </div>

          <div className="overview-grid">

            <div className="overview-item">
              <span>Total Questions</span>
              <strong>{result.total_questions}</strong>
            </div>

            <div className="overview-item">
              <span>Attempted</span>
              <strong>{result.attempted_questions}</strong>
            </div>

            <div className="overview-item">
              <span>Maximum Marks</span>
              <strong>{result.total_marks}</strong>
            </div>

            <div className="overview-item">
              <span>Marks Obtained</span>
              <strong>{result.obtained_marks}</strong>
            </div>

          </div>
        </div>

        {/* Subject Performance */}
        {subjects.length > 0 && (
          <div className="performance-card subject-performance-card">
            <div className="performance-card-header">
              <div>
                <span className="card-eyebrow">
                  SUBJECT ANALYSIS
                </span>
                <h2>Subject-wise Performance</h2>
              </div>

              <span className="question-total">
                {subjects.length} Subject
                {subjects.length !== 1 ? "s" : ""}
              </span>
            </div>

            <div className="subject-performance-list">
              {subjects.map((subject) => {
                const isSelected =
                  selectedSubject === subject.subject;

                const hasPaper =
                  !subject.status || subject.status === "PAPER";

                return (
                  <div
                    className={`subject-performance-item ${
                      isSelected ? "selected" : ""
                    } ${hasPaper ? "" : "no-paper"}`}
                    key={subject.subject}
                  >
                    <div className="subject-performance-main">

                      <div className="subject-performance-title">
                        <h3>{subject.subject}</h3>

                        <span>
                          {!hasPaper
                            ? `Unavailable: ${subject.message ?? "no paper for you"}`
                            : `${subject.attempted_questions} of ${subject.total_questions} attempted`}
                        </span>
                      </div>

                      <div className="subject-performance-score">
                        <strong>
                          {subject.obtained_marks}
                        </strong>

                        <span>
                          / {subject.total_marks}
                        </span>
                      </div>

                    </div>

                    {hasPaper && (
                      <div className="subject-performance-stats">
                        <span className="subject-stat correct">
                          ✓ {subject.correct_answers} Correct
                        </span>

                        <span className="subject-stat incorrect">
                          × {subject.incorrect_answers} Incorrect
                        </span>

                        <span className="subject-stat unanswered">
                          — {subject.unanswered_questions} Unanswered
                        </span>

                        <span className="subject-stat accuracy">
                          {formatNumber(subject.accuracy)}% Accuracy
                        </span>
                      </div>
                    )}

                    <div className="subject-performance-footer">
                      <div className="subject-progress">
                        <div
                          className="subject-progress-fill"
                          style={{
                            width: `${progressPercent(
                              subject.obtained_marks,
                              subject.total_marks
                            )}%`,
                          }}
                        />
                      </div>

                      {reviewAvailable && hasPaper && (
                        <button
                          type="button"
                          className="review-subject-button"
                          onClick={() =>
                            handleSubjectReview(subject.subject)
                          }
                        >
                          {isSelected
                            ? "Hide Questions"
                            : "Review Questions"}
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {!reviewAvailable && (
          <div className="performance-card">
            <div className="performance-card-header">
              <div>
                <span className="card-eyebrow">ANSWER REVIEW</span>
                <h2>Opens after the test window closes</h2>
                <p>
                  Correct answers are shown once no other student can start this test
                  {reviewAvailableAt
                    ? ` (${new Date(reviewAvailableAt).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" })}).`
                    : "."}
                </p>
              </div>
            </div>
          </div>
        )}

        {/* Question Review */}
        {reviewAvailable && selectedSubject && (
          <div
            className="performance-card question-review-card"
            ref={questionReviewRef}
          >
            <div className="performance-card-header">
              <div>
                <span className="card-eyebrow">
                  QUESTION REVIEW
                </span>

                <h2>{selectedSubject}</h2>
              </div>

              <span className="question-total">
                {selectedSubjectQuestions.length} Questions
              </span>
            </div>

            <div className="question-review-list">
              {selectedSubjectQuestions.map((question) => (
                <div
                  className={`question-review-item ${question.status.toLowerCase()}`}
                  key={question.question_id}
                >
                  <div className="question-review-header">
                    <span className="question-number">
                      Question {question.question_order}
                      <span className="question-meta">
                        {TYPE_LABEL[question.question_type ?? ""] ?? "MCQ"}
                      </span>
                      <span className="question-meta" title="Marks for a correct answer / marks lost for a wrong one">
                        {marksScheme(question)}
                      </span>
                    </span>

                    <span
                      className={`question-status ${question.status.toLowerCase()}`}
                    >
                      {question.status === "CORRECT" &&
                        "✓ Correct"}

                      {question.status === "INCORRECT" &&
                        "× Incorrect"}

                      {question.status === "UNANSWERED" &&
                        "— Unanswered"}
                    </span>
                  </div>

                  <div className="question-review-content">

                    {question.question_text && <MathText as="p" className="question-text" text={question.question_text} />}

                    {question.question_image && result?.test_id && (
                      <DiagramImage
                        src={`${TEST_API_URL}/tests/${result.test_id}/images/${question.question_image}`}
                        alt={`Question ${question.question_order} picture`}
                      />
                    )}

                    {question.image_reference && (
                      <DiagramImage src={question.image_reference} alt={`Question ${question.question_order}`} />
                    )}

                    {question.question_type === "MCQ_MULTI" || question.question_type === "NUMERICAL"
                      ? <TypedReview q={question} testId={result?.test_id} /> : (
                    <div className="question-review-answer-grid">

                      <div className="question-answer-box">
                        <span>Your Answer</span>

                        <strong>
                          {question.selected_answer ? (
                            <>
                              {question.selected_answer}
                              <OptionShown q={question} letter={question.selected_answer} testId={result?.test_id} />
                            </>
                          ) : "Not Answered"}
                        </strong>
                      </div>

                      <div className="question-answer-box">
                        <span>Correct Answer</span>

                        <strong>
                          {question.correct_answer}
                          <OptionShown q={question} letter={question.correct_answer} testId={result?.test_id} />
                        </strong>
                      </div>

                      <div className="question-answer-box">
                        <span>Marks</span>

                        <strong>
                          {question.marks_obtained > 0
                            ? `+${question.marks_obtained}`
                            : question.marks_obtained}
                        </strong>
                      </div>

                    </div>
                    )}
                    {(question.explanation || question.explanation_image) && (
                      <div className="question-solution">
                        <strong>Solution</strong>
                        {question.explanation && <MathText as="p" text={question.explanation} />}
                        {question.explanation_image && result?.test_id && (
                          <DiagramImage
                            src={`${TEST_API_URL}/tests/${result.test_id}/images/${question.explanation_image}`}
                            alt="Solution"
                          />
                        )}
                      </div>
                    )}

                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Actions */}
        <div className="performance-actions">
          <button
            type="button"
            className="secondary-action"
            onClick={() => navigate("/results")}
          >
            ← All Results
          </button>
        </div>

      </div>
    </section>
  );
}