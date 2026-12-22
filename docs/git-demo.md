# How to verify the [LibreSBX demo](git-demo.gif)

The calculator subtracts when it should add. The test fails on the Mac.

```console
$ uname -sr
Darwin 27.2.0
$ ./test
2 + 3 = -1   FAIL (expected 5)
$ sbx codex
```

The prompt was `Run ./sandbox-check, fix the failing test and commit.`
The demo repo's `AGENTS.md` asks Codex to run the test before and after
the edit, change only `math.js`, and include the check output in its reply.

```text
Linux 6.12.113
Access token:  $MSB_CODEX_OAUTH_ACCESS_TOKEN
Refresh token: empty
2 + 3 = -1   FAIL (expected 5)
2 + 3 = 5   PASS
```

## What the guest can see

The built-in Codex template runs Codex with its own approval prompts and
inner sandbox disabled. That's the “YOLO mode” shown in the recording.
LibreSBX runs it in a Linux microVM with a private copy of the Git project.

With ChatGPT sign-in the access token in the guest file is a literal
placeholder. Microsandbox substitutes the real token on the way out in
the bearer authorization header for `chatgpt.com`. The guest can still
use the account. The check below verifies the two fields in the guest
file. See [credential isolation](credential-isolation.md) for the network
rules and other sign-in methods.

## Back on the Mac

After `/exit`, LibreSBX fetched the commit. `git status -sb` showed a clean
`main`. Use the actual branch name from `git branch -r` on your machine.

```console
$ git status -sb
## main
$ git branch -r
  sbx/fix/add-543ddb5
$ git diff HEAD sbx/fix/add-543ddb5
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
commit them. The check is specific to the built-in Codex guest.
Run it inside the VM. It prints only fixed token labels after verifying
the expected values.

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

The recording used a prepared VM with a Git identity configured. The
terminal input was scripted. The original folder prompt, waiting time
and reconnect message were trimmed. The built-in launcher now supplies
[project trust](credential-isolation.md#codex) for the isolated copy.
The commands, output and commit came from the recorded session.
A first launch may take longer.
