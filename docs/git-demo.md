# Walkthrough of the demo

In the [recording](git-demo.gif), a calculator gets `2 + 3` wrong.
Codex fixes it in a copy of the repo. The original checkout stays on
`main` while the fix comes back on a separate branch.

## On the Mac

`uname -sr` prints the name and version of the kernel running on the Mac.
The test prints `-1` because the calculator subtracts instead of adding.

```console
$ uname -sr
Darwin 27.2.0
$ ./test
2 + 3 = -1   FAIL (expected 5)
$ sbx codex
```

## Inside the microVM

`sbx codex` starts Codex in a microVM with its own kernel and a private
copy of the project. Here's the prompt used in the demo.

> Run `./sandbox-check`, fix the failing test and commit.

The first line of the reply shows where Codex is running. The Mac reported
**Darwin 27.2.0**. Inside the microVM, the same project runs on **Linux 6.12.113**.

```text
Linux 6.12.113
Access token:  $MSB_CODEX_OAUTH_ACCESS_TOKEN
Refresh token: empty
2 + 3 = -1   FAIL (expected 5)
2 + 3 = 5   PASS
```

The highlighted `$MSB_CODEX_OAUTH_ACCESS_TOKEN` is a **placeholder**.
The real access token stays on the Mac. The refresh token field in the
guest is empty.
Microsandbox substitutes the real access token on the way out in the
authorization header for `chatgpt.com`. Codex can still use the account.
See [credential isolation](credential-isolation.md) for the details.

The demo repo's `AGENTS.md` asks Codex to change only `math.js`, run
the test before and after the edit, and include the results in its reply.
The last two lines show the result going from `-1` to `5`.

The “YOLO mode” label refers to Codex's own approval prompts and inner
sandbox being disabled. The microVM still isolates the session.

## Back on the Mac

After `/exit`, LibreSBX fetches the commit. The Mac still has a clean
checkout. To see what changed, compare `main` with the commit ID
Codex printed, `b947834` in this run.

```console
$ git status
On branch main
nothing to commit, working tree clean
$ git diff main b947834
```

```diff
 function add(a, b) {
-  return a - b
+  return a + b
 }
```

## Try it

Start with an empty Git repo, Node.js and [LibreSBX](../README.md#install).
Use a throwaway directory. Ignored and untracked files go into the copy too.
Sign in to Codex with ChatGPT on the host. This example assumes
`OPENAI_API_KEY` is unset.

Save the following three files, run `chmod +x test sandbox-check` and
commit them. Follow the commands above, using the commit ID from
your own run. Run `./sandbox-check` only inside
the built-in Codex VM. It checks the two token fields and prints fixed
labels so the values themselves stay out of the output.

### `math.js`

```js
function add(a, b) {
  return a - b
}

module.exports = { add }
```

### `test`

```js
#!/usr/bin/env node
const { add } = require('./math')
const result = add(2, 3)
const ok = result === 5
console.log(`2 + 3 = ${result}   ${ok ? 'PASS' : 'FAIL (expected 5)'}`)
process.exitCode = ok ? 0 : 1
```

### `sandbox-check`

```js
#!/usr/bin/env node
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const dir = process.env.CODEX_HOME || path.join(os.homedir(), '.codex')
const { tokens } = JSON.parse(fs.readFileSync(path.join(dir, 'auth.json'), 'utf8'))
if (tokens?.access_token !== '$MSB_CODEX_OAUTH_ACCESS_TOKEN' ||
    tokens?.refresh_token !== '') {
  console.error('Unexpected credential setup')
  process.exit(1)
}
console.log(os.type(), os.release())
console.log('Access token:  $MSB_CODEX_OAUTH_ACCESS_TOKEN')
console.log('Refresh token: empty')
```

## Recording notes

The recording used a prepared VM with a Git identity configured. The
terminal input was scripted. The original folder prompt, waiting time
and reconnect message were trimmed. The built-in launcher now supplies
[project trust](credential-isolation.md#codex) for the isolated copy.
The final Git commands were recorded separately in the same checkout
using the commit returned by Codex.
A first launch may take longer.
