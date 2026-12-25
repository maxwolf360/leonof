ALTER TABLE paid_prompts ADD COLUMN title text CHECK (char_length(title) BETWEEN 1 AND 100);
