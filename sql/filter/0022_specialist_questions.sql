-- Оригиналы только тех вопросов, которые были замаскированы в истории чата.
CREATE TABLE specialist_questions (
    request_id uuid PRIMARY KEY REFERENCES messages(request_id) ON DELETE CASCADE,
    original text NOT NULL CHECK (length(original) BETWEEN 1 AND 4096)
);
GRANT SELECT, INSERT ON specialist_questions TO filter_api;
