-- A new tool: the agent chooses which rows of a spreadsheet the user sees next to the answer.
-- It comes with run_python: the same roles may use it, on the same files.
INSERT INTO role_tools (role, tool)
SELECT role, 'files:show_rows' FROM role_tools WHERE tool = 'files:run_python';

UPDATE files SET capabilities = capabilities || '{show_rows}' WHERE 'run_python' = ANY(capabilities);
