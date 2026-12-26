-- Initial schema; a semicolon in a comment; must not split statements
CREATE TABLE IF NOT EXISTS users (
  id SERIAL PRIMARY KEY,
  email VARCHAR(255) NOT NULL UNIQUE
);

CREATE TABLE public.todos (
  id BIGSERIAL PRIMARY KEY,
  user_id INTEGER,
  title TEXT NOT NULL,
  done BOOLEAN DEFAULT false,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT now()
);

CREATE OR REPLACE FUNCTION touch() RETURNS trigger AS $$
BEGIN
  NEW.created_at = now(); RETURN NEW;
END;
$$ LANGUAGE plpgsql;
