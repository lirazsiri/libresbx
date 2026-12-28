#!/bin/bash
# Validate the files against the publisher, independently of index freshness.
set -euo pipefail
repo=lirazsiri/libresbx
type=https://docs.pypi.org/attestations/publish/v1
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
for attempt in {1..12}; do
  curl -fsS --retry 2 https://pypi.org/pypi/libresbx/json -o "$tmp/project.json"
  version=$(jq -er '.info.version | select(test("^[0-9]+[.][0-9]+[.][0-9]+$"))' "$tmp/project.json")
  details="https://pypi.org/project/libresbx/$version/#libresbx-$version.tar.gz"
  if grep -Fq "$details" README.md; then break; fi
  echo "Waiting for PyPI metadata ($attempt/12)"
  sleep 10
done
grep -Fq "$details" README.md || { echo "::error::Update the PyPI provenance link to $details"; exit 1; }
cd "$tmp"
commit=$(gh api "repos/$repo/commits/v$version" --jq .sha)
base="https://pypi.org/integrity/libresbx/$version"
jq -e --arg ver "$version" '
  (["manylinux_2_28_x86_64", "manylinux_2_28_aarch64", "macosx_14_0_arm64"] +
    (if ($ver | split(".") | map(tonumber)) >= [1,2,0] then ["win_amd64"] else [] end)) as $platforms |
  ("libresbx-" + $ver) as $base |
  (.info.name == "libresbx") and
  ([.urls[].filename] | sort) ==
    (([$base + ".tar.gz"] + ($platforms | map($base + "-py3-none-" + . + ".whl"))) | sort) and
  all(.urls[]; (.filename | test("^libresbx-[a-zA-Z0-9._-]+$")) and
    (.url | startswith("https://files.pythonhosted.org/")) and
    (.digests.sha256 | test("^[0-9a-f]{64}$")))' project.json
jq -r '.urls[] | [.filename, .url, .digests.sha256] | @tsv' project.json > files
while read -r file url hash; do
  curl -fsS --retry 3 "$url" -o "$file"
  printf '%s  %s\n' "$hash" "$file" | shasum -a 256 --check
  curl -fsS --retry 3 "$base/$file/provenance" -o provenance.json
  # Restore the Sigstore bundle from PEP 740's certificate, log and DSSE
  # fields. Feed the original signed bytes to the verifier unchanged.
  jq -ce --arg repo "$repo" --arg file "$file" --arg hash "$hash" --arg type "$type" '
    .attestation_bundles[] | select(.publisher.kind == "GitHub" and
      .publisher.repository == $repo and .publisher.workflow == "publish.yml" and
      .publisher.environment == "pypi") | .attestations[] | select(.version == 1 and
      (.verification_material.transparency_entries | length) > 0) |
    (.envelope.statement | @base64d | fromjson) as $s |
    select($s.predicateType == $type and $s.subject == [{name:$file,digest:{sha256:$hash}}]) |
    {mediaType:"application/vnd.dev.sigstore.bundle.v0.3+json",
     verificationMaterial:{certificate:{rawBytes:.verification_material.certificate},
       tlogEntries:.verification_material.transparency_entries},
     dsseEnvelope:{payloadType:"application/vnd.in-toto+json", payload:.envelope.statement,
       signatures:[{sig:.envelope.signature}]}}' provenance.json > bundle.jsonl
  gh attestation verify "$file" --repo "$repo" --bundle bundle.jsonl \
    --predicate-type "$type" --source-ref "refs/tags/v$version" --source-digest "$commit" \
    --signer-workflow "$repo/.github/workflows/publish.yml" --deny-self-hosted-runners
  echo "Verified $file against $commit"
done < files

# A missing entry on publication day is an indexing delay. Keep checking
# daily, and fail immediately on conflicting evidence or any other error.
status=$(curl -sS --retry 3 -o index.json -w '%{http_code}' \
  "https://api.deps.dev/v3/systems/pypi/packages/libresbx/versions/$version")
if [[ "$status" == 404 ]] && jq -e '
    [.urls[].upload_time | .+"Z" | fromdateiso8601] | min as $time |
    $time <= now and now - $time < 86400' project.json >/dev/null; then
  echo "::warning::PyPI signatures verified. deps.dev has not indexed $version yet. The scheduled check will retry."
  exit 0
fi
test "$status" = 200
urls=$(jq -c --arg base "$base" '[.urls[].filename | $base + "/" + . + "/provenance"]' project.json)
jq -e --argjson urls "$urls" --arg commit "$commit" --arg type "$type" '
  [.attestations[] | select(.type == $type)] |
  length > 0 and all(.[]; .url as $url |
    ($urls | index($url)) != null and .verified == true and
    .sourceRepository == "https://github.com/lirazsiri/libresbx" and
    .commit == $commit)' index.json
