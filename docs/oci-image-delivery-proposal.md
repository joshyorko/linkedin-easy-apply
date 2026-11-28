# Private OCI image delivery proposal

Status: reviewed, manually dispatched private image publisher is present in
`.github/workflows/application-image.yml`. It is not run on pull requests or
pushes, requires dispatch from main plus the exact confirmation phrase and the
`easy-apply-private-image` GitHub Environment, and refuses to create a package
or change visibility. No live image has been published by this workflow. The
existing qualification workflow remains unchanged. The failed archive publisher
is replaced; both canonical compressed images exceeded its consumer limit.
Do not split archives or repeat compression attempts.

Before enabling this environment, the owner must configure required reviewers,
set `EASY_APPLY_PRIVATE_IMAGE_APPROVED=true`, and provision
`GHCR_METADATA_READ_TOKEN` with metadata-read-only access to the expected
account/package. A manually typed phrase is not a substitute for actual
required-reviewer protection.

## Observed capability and missing access

The public repository is `joshyorko/linkedin-easy-apply`. Its current operator
connection reports repository administration and push permissions, but a
read-only container-package inventory returned HTTP 403 requiring
`read:packages`. Repository access does not establish package access. The
publisher proposes `ghcr.io/joshyorko/linkedin-easy-apply`; no package with
that exact reference, package visibility, Actions grant, or target-local pull
identity has been verified. The workflow uses owner-provisioned
`GHCR_METADATA_READ_TOKEN` to verify the authenticated owner and the exact
existing package name, container type, and private visibility through the
documented package metadata endpoint. It does not call an undocumented package
repository-list endpoint. It does not create the package or change visibility.
The job token receives `packages:write` only inside the manually dispatched
publisher job. GitHub enforces package write access during the actual push. No
target credential or registry access was inspected; no live deployment is
included.

GHCR is the proposed route because GitHub Actions can publish with its scoped
`GITHUB_TOKEN` and consumers can pull immutable digests. The package's
visibility is checked with the separate owner-provisioned metadata-only token.
Any repository write grant is enforced by GHCR at the push operation; never
infer package write access from this public repository or automatically create
a package.

GitHub currently states that Container registry storage and bandwidth are free.
That does not authorize paid Actions capacity, another registry, or a future
billing change. The proposed native ARM64 hosted runner is the same class used
by existing qualification, with a bounded job timeout. Recheck policy before
enabling publication and stop if it introduces charges.

Sources: [GHCR authentication and digest pulls](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry),
[GitHub Packages billing](https://docs.github.com/en/billing/managing-billing-for-your-products/managing-billing-for-github-packages).

## Proposed reviewed workflow

The publisher is manually dispatched only from the exact repository's main,
with no pull-request or push publication. It requires the owner-approved
environment variable `EASY_APPLY_PRIVATE_IMAGE_APPROVED=true` and the exact
operator input `PUBLISH_FIXED_SOURCE`. The GitHub Environment must have an
actual required-reviewer protection rule configured by the owner. Use the
existing pinned checkout action with `persist-credentials: false`, fixed application source
`2bcca19b0eff40bdd14808fbb1e951fb126184ba`, and the existing
`qualification/Dockerfile` application target. Require a clean checkout and
native `linux/arm64`. The application source must not be edited during the build.

The fixed build uses CPython 3.12.11, Actions Runtime 1.1.2 and actions-core 1.1.0.
The ARM64 runtime wheel SHA256 is
`6ba7796dc2520fbffe12e9c023efb915144a2dda0b1865e0d12dd1faaf421a7d`.
The Dockerfile verifies this wheel and imports public package version 0.0.2.
Do not substitute the historical root Dockerfile or the synthetic fixture target.

The publisher job has only `contents: read` and `packages: write`. A separate
owner-provisioned `GHCR_METADATA_READ_TOKEN` with read-only package metadata
access verifies the package before any build. The fixed application build and
publication stay in the one isolated write job because the
image exceeds artifact limits; the token is not passed into Docker build,
runtime, or application source. Login with the job's ephemeral `GITHUB_TOKEN`
through stdin and an ephemeral Docker configuration, removed after both push
and independent readback. Do not add a stored writer PAT, export a token, print
auth data or reuse the publisher credential on the target. Pin any new
third-party action to a reviewed full SHA.

Before login/push, query the owner-approved metadata token and fail unless the
expected account owns the existing package and its visibility is private. Do
not automatically change visibility, grant access or create a package. If the
publish job lacks package write access, GitHub rejects the push.
Push an identifiable source/run/attempt tag for discovery only. Resolve the
registry manifest digest from the push result and independently read it back.
All acceptance and deployment references must use `approved-image@sha256:...`,
never a tag. Verify the selected manifest/config declares `linux/arm64`, and
bind its config digest to the built Docker image ID. A manifest digest and a
Docker image/config ID are different identities and must both be retained.

Publish small provenance as a normal Actions artifact: repository, fixed
application source revision, reviewed workflow revision, run ID/attempt,
Dockerfile hash, complete checkout-source hashes, packaged `package.yaml` and
`src/` hashes read back from the image, startup-script hash, OCI source/revision
labels, config digest, registry manifest digest, media type and platform.
Verify the packaged source and startup script before publishing. No profile,
database, credential, private consumer source or host configuration belongs in
the image or provenance. Registry delivery removes the large ZIP dependency;
it does not remove immutable-byte verification or normal review.

## Target pull and acceptance gate

No target action is part of the publisher. Before an integrated deployment,
establish existing private registry read access through the normal target
process. Prefer an already-approved dedicated identity limited to this package,
with pull/read access only. GitHub documents a classic PAT with `read:packages`
for external private pulls; do not assume a fine-grained PAT or repository
credential works. If no approved local credential exists, stop at that exact
provisioning gate. Do not transfer a developer token, Actions token, secret
file or private source to make the pull work.

The target must independently pull the reviewed manifest digest, verify the
platform/config/source/provenance and retain the receipt. Test only disposable
synthetic peer, database and worker resources. The next cold test must make the
Rails client the first recorded-export caller, then test warm and first-call
after restart of only that owned disposable peer. Keep seeded durable replay,
production promotion and real sign-in as distinct gates. Existing services,
profiles, volumes, ingress and bundled integration stay untouched.

## Artifact and rollback contract

The workflow emits provenance for the exact reviewed workflow SHA, application
source SHA, run/attempt, package reference, private-visibility metadata check,
manifest digest, config digest, `linux/arm64` platform and packaged-source
hashes. The downstream deployment handoff must also bind its own verified
provenance-artifact digest.
Neither an unverified tag nor the old receipt-only fixture artifact qualifies.
There is no registry artifact identity yet.

Keep the existing deployed image, source, persistent volume and rollback receipt
until independent consumer acceptance and a separately reviewed promotion pass.
The OCI candidate is initially disposable only. A future promotion must record
both old and new immutable identities, preserve the existing volume, and make
rollback restore the previous exact image/configuration without replaying
synthetic fixtures or transferring a browser profile. Do not delete a previous
registry digest needed for rollback. No production replacement, schema rollback,
bundle deletion or login is authorized by publishing an image.

Concrete remaining gates: normal review/merge of the workflow; the owner
configures the environment's actual required-reviewer rule and the exact
approved environment variable; provisions the metadata-only package-read
token; and ensures the exact existing private package exists. Then manually
dispatch fixed-source publication. The push itself confirms publisher write
access. If the target or its trusted deploy runner pulls the private image,
provision the package-read identity there; a trusted SSH image transfer avoids
that extra target credential. Package access is currently unproven, so no live
registry publication or target operation has been attempted.
