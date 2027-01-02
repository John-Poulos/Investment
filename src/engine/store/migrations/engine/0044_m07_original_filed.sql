-- M07: a Form 4/A that cancels the original (D-M07-26, D-SEC-38, D-STO-45).
-- The date of the original submission as the 4/A states it (dateOfOriginalSubmission, parser
-- form4-3); NULL = not a 4/A, not stated, or not re-parsed yet.
ALTER TABLE form4_doc ADD COLUMN original_filed TEXT;
