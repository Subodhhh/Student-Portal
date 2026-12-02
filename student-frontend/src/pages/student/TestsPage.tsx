import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import "../../styles/TestsPage.css";

import {
  ENROLLMENT_API_URL,
  ATTEMPT_API_URL,
  TEST_API_URL,
} from "../../hooks/api";
import { isNoAttempt } from "../../hooks/attempts";

type Enrollment = {
  enrollment_id: string;
  provider: {
    provider_id: string;
    name: string;
    email: string;
    phone: string;
    address: string;
  };
  branch: {
    branch_id: string;
    name: string;
    city: string | null;
    state: string | null;
    address: string | null;
    pincode: string | null;
  };
  status: string;
  enrolled_at: string;
  batches: {
    batch_id: string;
    name: string;
    start_date: string;
    end_date: string;
  }[];
};

type TestSection = {
  position: number;
  subject: string;
  status: string;                // PAPER, or why there is no paper for this student
  message: string | null;
  question_count: number;
};

type Test = {
  test_id: string;
  name: string;
  provider: {
    provider_id: string;
    name: string;
  };
  branch: {
    branch_id: string;
    name: string;
    city: string | null;
    state: string | null;
  };
  description: string | null;
  duration_minutes: number;
  total_questions: number | null;   // null: a Global Test with paper choice whose papers are not chosen yet
  total_marks: number | null;
  start_at: string | null;
  end_at: string | null;
  status: string;
  global_occurrence_id?: string | null;  // a unified Global Test: one exam with papers from your institutes
  sections?: TestSection[] | null;       // every configured subject, in order (unified Global Test only)
};

type Attempt = {
  attempt_id: string;
  test_id: string;
  started_at: string;
  expires_at: string;
  status: "IN_PROGRESS" | "SUBMITTED" | "AUTO_SUBMITTED";
};

function formatDate(date: string | null) {
  if (!date) {
    return "Date not specified";
  }

  return new Date(date).toLocaleDateString("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric",
  });
}

function TestsPage() {
  const navigate = useNavigate();

  const [enrollments, setEnrollments] = useState<Enrollment[]>([]);
  const [tests, setTests] = useState<Test[]>([]);
  const [attempts, setAttempts] = useState<
    Record<string, Attempt | null>
  >({});

  const [search, setSearch] = useState("");
  const [selectedProvider, setSelectedProvider] =
    useState("All Providers");

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;

    async function fetchData() {
      try {
        setLoading(true);
        setError("");

        const [enrollmentsResponse, testsResponse] =
          await Promise.all([
            fetch(`${ENROLLMENT_API_URL}/enrollments`, {
              credentials: "include",
            }),
            fetch(`${TEST_API_URL}/tests`, {
              credentials: "include",
            }),
          ]);

        if (!enrollmentsResponse.ok) {
          throw new Error(
            `Failed to fetch enrollments: ${enrollmentsResponse.status}`
          );
        }

        if (!testsResponse.ok) {
          throw new Error(
            `Failed to fetch tests: ${testsResponse.status}`
          );
        }

        const enrollmentData: Enrollment[] =
          await enrollmentsResponse.json();

        const testData: Test[] =
          await testsResponse.json();

        /*
         * 404 or {has_attempt: false} means not started; any other
         * failed lookup is an error, never treated as "not started".
         */
        const attemptResults = await Promise.all(
          testData.map(async (test) => {
            try {
              const response = await fetch(
                `${ATTEMPT_API_URL}/attempts/test/${test.test_id}`,
                {
                  credentials: "include",
                }
              );

              if (response.status === 404) {
                return {
                  testId: test.test_id,
                  attempt: null,
                };
              }

              if (!response.ok) {
                throw new Error(`Failed to fetch attempt: ${response.status}`);
              }

              const body: unknown = await response.json();

              if (isNoAttempt(body)) {
                return {
                  testId: test.test_id,
                  attempt: null,
                };
              }

              return {
                testId: test.test_id,
                attempt: body as Attempt,
              };
            } catch (attemptError) {
              console.error(
                "Failed to fetch attempt:",
                attemptError
              );

              // an unknown attempt state is an error, never "not started": the page reports it instead of offering Start Test
              throw attemptError;
            }
          })
        );

        const attemptMap: Record<
          string,
          Attempt | null
        > = {};

        attemptResults.forEach(
          ({ testId, attempt }) => {
            attemptMap[testId] = attempt;
          }
        );

        if (cancelled) {
          return;
        }

        // Set everything together so submitted tests never flash in the list.
        setEnrollments(enrollmentData);
        setTests(testData);
        setAttempts(attemptMap);
      } catch (loadError) {
        console.error(
          "Failed to load tests:",
          loadError
        );

        if (!cancelled) {
          setError("Unable to load tests.");
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }

    fetchData();

    return () => {
      cancelled = true;
    };
  }, []);

  const providers = [
    "All Providers",
    ...Array.from(
      new Set(
        enrollments.map(
          (enrollment) =>
            enrollment.provider.name
        )
      )
    ),
  ];

  const filteredTests = useMemo(() => {
    const searchText = search.trim().toLowerCase();

    return tests.filter((test) => {
      const attempt = attempts[test.test_id];

      const isSubmitted =
        attempt?.status === "SUBMITTED" ||
        attempt?.status === "AUTO_SUBMITTED";

      // Submitted tests belong in Scheduled Tests -> Completed.
      if (isSubmitted) {
        return false;
      }

      // A unified Global Test belongs to none of the institutes alone (its subjects come from each of them): shown under every filter.
      const matchesProvider =
        selectedProvider === "All Providers" ||
        !!test.global_occurrence_id ||
        test.provider.name === selectedProvider;

      const searchableText = [
        test.name,
        test.global_occurrence_id ? "Global Test" : test.provider.name,
        test.branch.name,
        test.description ?? "",
      ]
        .join(" ")
        .toLowerCase();

      const matchesSearch =
        searchableText.includes(searchText);

      return matchesProvider && matchesSearch;
    });
  }, [
    tests,
    attempts,
    search,
    selectedProvider,
  ]);

  const isFiltering =
    search.trim() !== "" ||
    selectedProvider !== "All Providers";

  function openTest(testId: string) {
    window.open(
      `/tests/${testId}/attempt`,
      "_blank"
    );
  }

  function openDetails(testId: string) {
    navigate(`/tests/${testId}`);
  }

  return (
    <section className="tests-page">
      <div className="tests-filters">
        <div className="tests-search">
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            aria-hidden="true"
          >
            <circle
              cx="11"
              cy="11"
              r="7"
            />

            <path d="m20 20-4-4" />
          </svg>

          <input
            type="text"
            placeholder="Search available tests..."
            value={search}
            onChange={(event) =>
              setSearch(event.target.value)
            }
          />
        </div>

        <div className="tests-provider-filter">
          <label htmlFor="provider">
            Provider
          </label>

          <select
            id="provider"
            value={selectedProvider}
            onChange={(event) =>
              setSelectedProvider(event.target.value)
            }
          >
            {providers.map((provider) => (
              <option
                key={provider}
                value={provider}
              >
                {provider}
              </option>
            ))}
          </select>
        </div>
      </div>

      {loading ? (
        <div className="tests-loading">
          Loading your available tests...
        </div>
      ) : error ? (
        <div className="tests-empty">
          <h3>Unable to load tests</h3>

          <p>{error}</p>
        </div>
      ) : filteredTests.length > 0 ? (
        <div className="tests-list">
          {filteredTests.map((test) => {
            const attempt =
              attempts[test.test_id];

            const isResume =
              attempt?.status === "IN_PROGRESS";

            return (
              <article
                className="test-card portal-hover-card"
                key={test.test_id}
              >
                <div className="test-card-main">
                  <div className="test-card-title-row">
                    <h3>{test.name}</h3>

                    <span
                      className={
                        isResume
                          ? "test-status test-status-in-progress"
                          : "test-status test-status-available"
                      }
                    >
                      {isResume
                        ? "In Progress"
                        : "Available"}
                    </span>
                  </div>

                  <div className="test-provider">
                    <svg
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      aria-hidden="true"
                    >
                      <path d="M3 21h18" />
                      <path d="M5 21V5l7-3 7 3v16" />
                      <path d="M9 9h1" />
                      <path d="M14 9h1" />
                      <path d="M9 13h1" />
                      <path d="M14 13h1" />
                      <path d="M10 21v-4h4v4" />
                    </svg>

                    <span>
                      {test.global_occurrence_id ? "Global Test" : test.provider.name}
                    </span>
                  </div>

                  <p className="test-description">
                    {test.description ??
                      "No description available."}
                  </p>

                  <div className="test-meta">
                    <span>
                      <strong>
                        {test.branch.name}
                      </strong>
                    </span>

                    <span>
                      {formatDate(test.start_at)}
                    </span>

                    <span>
                      {test.duration_minutes} min
                    </span>

                    <span>
                      {test.total_questions === null ? "Questions depend on your papers" : `${test.total_questions} Questions`}
                    </span>

                    {test.total_marks !== null && (
                      <span>
                        {test.total_marks} Marks
                      </span>
                    )}
                  </div>
                </div>

                <div className="test-card-action">
                  {test.total_questions === null ? (
                    // a Global Test with paper choice: the student chooses their papers on the details page first
                    <button type="button" onClick={() => openDetails(test.test_id)}>
                      Choose Papers
                    </button>
                  ) : test.total_questions === 0 ? (
                    // a Global Test card without any paper for this student: it explains each subject, nothing to start
                    <button type="button" className="test-details-link" onClick={() => openDetails(test.test_id)}>
                      No paper available · View Details
                    </button>
                  ) : (
                  <button
                    type="button"
                    className={
                      isResume
                        ? "resume-test-button"
                        : ""
                    }
                    onClick={() =>
                      // a Global Test is started from its details page, where the student reviews their papers first
                      test.global_occurrence_id && !isResume ? openDetails(test.test_id) : openTest(test.test_id)
                    }
                  >
                    {isResume
                      ? "Resume Test"
                      : test.global_occurrence_id ? "View Papers" : "Start Test"}
                  </button>
                  )}
                </div>
              </article>
            );
          })}
        </div>
      ) : (
        <div className="tests-empty">
          <div className="tests-empty-icon">
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              aria-hidden="true"
            >
              <rect
                x="5"
                y="3"
                width="14"
                height="18"
                rx="2"
              />

              <path d="M9 8h6" />
              <path d="M9 12h6" />
              <path d="M9 16h3" />
            </svg>
          </div>

          <h3>No available tests</h3>

          <p>
            {isFiltering
              ? "There are no available tests matching your current search or provider selection."
              : "There are no tests available for you right now."}
          </p>
        </div>
      )}
    </section>
  );
}

export default TestsPage;