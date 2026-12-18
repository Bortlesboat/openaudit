-- Who found a known error, when someone outside the staff reported it: `Credit[]` from the spec.
-- AlterTable
ALTER TABLE "eval_sample_issue" ADD COLUMN "credits" JSONB NOT NULL DEFAULT '[]';
