from pathlib import Path

import yaml


WORKFLOW = Path(__file__).parents[1] / ".github/workflows/application-image.yml"
SOURCE_REVISION = "2bcca19b0eff40bdd14808fbb1e951fb126184ba"
IMAGE = "ghcr.io/joshyorko/linkedin-easy-apply"


def test_publication_is_manual_main_only_and_explicitly_confirmed():
    workflow = yaml.load(WORKFLOW.read_text(), Loader=yaml.BaseLoader)
    assert list(workflow["on"]) == ["workflow_dispatch"]
    assert "confirm_publication" in workflow["on"]["workflow_dispatch"]["inputs"]
    build = workflow["jobs"]["publish"]
    assert "github.ref == 'refs/heads/main'" in build["if"]
    assert "github.repository == 'joshyorko/linkedin-easy-apply'" in build["if"]
    assert "inputs.confirm_publication == 'PUBLISH_FIXED_SOURCE'" in build["if"]
    assert build["environment"] == "easy-apply-private-image"
    assert "ubuntu-24.04-arm" in build["runs-on"]
    assert build["permissions"]["packages"] == "write"
    assert build["permissions"]["contents"] == "read"


def test_publisher_is_fail_closed_on_unapproved_or_absent_private_package():
    content = WORKFLOW.read_text()
    assert IMAGE in content
    assert "visibility" in content and "private" in content
    assert "repository" in content and "GITHUB_REPOSITORY" in content
    assert "set -euo pipefail" in content
    assert "confirm_publication" in content
    assert "PUBLISH_FIXED_SOURCE" in content
    assert "refusing to create or change visibility" in content
    assert "GHCR_METADATA_READ_TOKEN" in content
    assert "vars.EASY_APPLY_PRIVATE_IMAGE_APPROVED" in content
    assert "https://api.github.com/user" in content
    assert "packages/container/linkedin-easy-apply" in content
    assert "/repositories" not in content
    assert "EASY_APPLY_PRIVATE_IMAGE_APPROVED" in content
    proposal = WORKFLOW.parent.parent.parent / "docs/oci-image-delivery-proposal.md"
    assert "actual required-reviewer" in proposal.read_text()


def test_artifact_is_immutable_and_provenance_binds_image_to_source():
    content = WORKFLOW.read_text()
    assert SOURCE_REVISION in content
    assert "sha256:" in content
    assert "image_id" in content
    assert "manifest_digest" in content
    assert "steps.publish.outputs.digest" in content
    assert "docker buildx imagetools inspect --raw" in content
    assert "hashlib.sha256(manifest_path.read_bytes()).hexdigest()" in content
    assert "checkout_source_sha256" in content
    assert "packaged_source_sha256" in content
    assert "org.opencontainers.image.revision" in content
    assert "linux/arm64" in content
    assert "upload-artifact@" in content
    assert "docker save" not in content
    assert "if: ${{ false }}" not in content
