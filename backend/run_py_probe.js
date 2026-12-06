const { spawnSync } = require("child_process");
const fs = require("fs");

const exe = process.argv[2] || "C:\\Python315\\python.exe";
const args = process.argv.slice(3);
const r = spawnSync(exe, args, { timeout: 20000, encoding: "utf8" });
fs.writeFileSync(
  "py_probe.json",
  JSON.stringify(
    {
      status: r.status,
      signal: r.signal,
      error: r.error ? String(r.error) : null,
      stdout: r.stdout,
      stderr: r.stderr,
    },
    null,
    2,
  ),
);
