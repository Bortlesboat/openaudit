-- A status page for each submission: a random link token, a message to the sender and the time of
-- the last status change. The statuses become reviewing | more_info | accepted | rejected. The CHECK
-- still allows received and declined, so older code on the same database keeps working.
ALTER TABLE "submission" ADD COLUMN "token" TEXT NOT NULL DEFAULT replace(gen_random_uuid()::text, '-', '');
ALTER TABLE "submission" ADD COLUMN "message" TEXT;
ALTER TABLE "submission" ADD COLUMN "statusAt" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP;
UPDATE "submission" SET "statusAt" = "updatedAt";

CREATE UNIQUE INDEX "submission_token_key" ON "submission"("token");

ALTER TABLE "submission" DROP CONSTRAINT "submission_status_check";
ALTER TABLE "submission" ADD CONSTRAINT "submission_status_check"
    CHECK ("status" IN ('reviewing', 'more_info', 'accepted', 'rejected', 'received', 'declined'));
ALTER TABLE "submission" ALTER COLUMN "status" SET DEFAULT 'reviewing';
UPDATE "submission" SET "status" = 'reviewing' WHERE "status" = 'received';
UPDATE "submission" SET "status" = 'rejected' WHERE "status" = 'declined';
