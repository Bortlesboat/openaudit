-- Our or the finder's reports of a known error to the dataset maintainers: [{ url, title? }].
-- AlterTable
ALTER TABLE "eval_sample_issue" ADD COLUMN "reports" JSONB NOT NULL DEFAULT '[]';
