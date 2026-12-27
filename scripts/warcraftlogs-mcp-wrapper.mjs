import { spawn } from "node:child_process";
import { StringDecoder } from "node:string_decoder";

const isWin = process.platform === "win32";
const command = isWin ? "cmd.exe" : "npx";
const args = isWin
  ? ["/d", "/c", "npx", "-y", "warcraftlogs-mcp@latest"]
  : ["-y", "warcraftlogs-mcp@latest"];

const child = spawn(command, args, {
  stdio: ["pipe", "pipe", "inherit"],
  env: process.env,
  windowsHide: true,
});

process.stdin.pipe(child.stdin);

const decoder = new StringDecoder("utf8");
let buffer = "";

function transformLine(line) {
  const trimmed = line.replace(/\r$/, "");
  if (!trimmed) return null;

  try {
    const msg = JSON.parse(trimmed);
    const result = msg && typeof msg === "object" ? msg.result : null;

    if (
      result &&
      typeof result === "object" &&
      result.structuredContent !== undefined
    ) {
      const jsonText = JSON.stringify(result.structuredContent);
      result.content = [{ type: "text", text: jsonText }];
      return JSON.stringify(msg);
    }
  } catch {
    // Non-JSON or unexpected frame: pass through unchanged.
  }

  return trimmed;
}

child.stdout.on("data", (chunk) => {
  buffer += decoder.write(chunk);
  let newlineIndex;
  while ((newlineIndex = buffer.indexOf("\n")) !== -1) {
    const line = buffer.slice(0, newlineIndex);
    buffer = buffer.slice(newlineIndex + 1);
    const out = transformLine(line);
    if (out !== null) {
      process.stdout.write(out + "\n");
    }
  }
});

child.stdout.on("end", () => {
  buffer += decoder.end();
  if (buffer.length > 0) {
    const out = transformLine(buffer);
    if (out !== null) {
      process.stdout.write(out + "\n");
    }
  }
});

child.on("error", (err) => {
  process.stderr.write(`warcraftlogs-mcp-wrapper failed to start: ${err.message}\n`);
  process.exit(1);
});

child.on("exit", (code, signal) => {
  if (signal) {
    process.kill(process.pid, signal);
  } else {
    process.exit(code ?? 0);
  }
});

for (const sig of ["SIGINT", "SIGTERM"]) {
  process.on(sig, () => {
    if (!child.killed) child.kill(sig);
  });
}
