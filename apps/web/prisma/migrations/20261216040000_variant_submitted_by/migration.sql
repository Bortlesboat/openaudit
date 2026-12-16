-- Who submitted a method variant, when not its authors: `Credit[]` from the spec.
-- AlterTable
ALTER TABLE "method_variant" ADD COLUMN "submittedBy" JSONB NOT NULL DEFAULT '[]';
