ALTER TABLE todos ADD CONSTRAINT todos_user_fk FOREIGN KEY (user_id) REFERENCES users;
ALTER TABLE todos ADD COLUMN priority SMALLINT NOT NULL DEFAULT 0, ADD UNIQUE (user_id, title);
CREATE INDEX todos_created_idx ON todos USING btree (created_at DESC);
CREATE TABLE "Audit" ("id" SERIAL NOT NULL, "todoId" INTEGER NOT NULL, CONSTRAINT "Audit_pkey" PRIMARY KEY ("id"));
