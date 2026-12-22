# Try Git isolation without an agent

After [installation](../README.md#install), start in a throwaway Git project
with a README committed on `main`. Keep secrets out of the directory. Ignored
and untracked files are copied too.

On the host, check the file and start a shell with guest networking off.

```sh
cat README.md
sbx --no-net sh
```

In the VM, edit the copy and commit. The demo uses a VM with a Git identity
already configured. If needed, set `git config user.name` and
`git config user.email` in the guest repo first.

```sh
echo "Hello from the VM" >> README.md
cat README.md
git commit -am "Add a greeting"
exit
```

Back on the host, the original file still contains only `# hello`.

```sh
cat README.md
git branch -r
git diff HEAD..sbx/main
```

Use the branch name shown by `git branch -r` if it differs. The diff shows
`+Hello from the VM`. Nothing has been merged. Changes left uncommitted
are still in the VM.

The [agent quick start](../README.md#quick-start) uses the same workflow with
`sbx codex`, `sbx claude` or `sbx opencode`.
