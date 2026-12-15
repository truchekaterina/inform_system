-- Для старых незавершённых резервирований отсчёт начинается с миграции.
ALTER TABLE chat_operations ADD COLUMN reserved_at timestamptz NOT NULL DEFAULT clock_timestamp();
