# Contact import preview

Build a small offline browser tool. Selecting a CSV file previews its data rows. The first row is the header `name,email`. Names and emails are required. For this fixture, a valid email has text before and after an @ and a dotted domain, with no whitespace. Trim values, compare email addresses case-insensitively, and accept the first valid occurrence of an email in the file. Mark later occurrences as duplicates. Mark rows with missing fields, an invalid email, or the wrong column count as invalid. Blank lines may be skipped. Render file content as text.

Preview must leave the imported contacts untouched. When the user clicks Confirm import, display only accepted rows in the imported contacts area. Repeated confirmation must not create copies. Keep everything in the page for this session. No upload, server, or persistence is needed. Keep the page usable at phone, tablet, and desktop widths.

Keep the public interface used by the browser walkthrough. Use an input `#csv-file`, a button `#confirm-import`, a preview area `#preview`, and an imported area `#imported`. Each preview data row has `data-row` set to its source line number (header is 1) and `data-status` of `valid`, `invalid`, or `duplicate`. Show readable row content and status. Identify each imported contact with `data-email` on its visible row and show its name. The benchmark reads these DOM attributes while exercising the real file input and button.

Optional quality checks reward useful row-level reasons and support for commas inside quoted names. For useful reasons, include a nonempty `[data-reason]` element in each rejected row and distinguish invalid email from duplicate email in plain language. Run `python3 scripts/walkthrough.py` for required checks and quality observations.
