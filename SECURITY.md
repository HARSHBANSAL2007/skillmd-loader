# Security

## Trust model

The Python application and its chosen roots are trusted. Files under those roots
can come from untrusted package authors. Manifests, metadata, Markdown and resource
bytes remain untrusted after parsing. The loader does not interpret commands,
URLs, templates, tool permissions or embedded instructions. Callers decide
whether to disclose content to a model and must enforce tool permissions.

This is a bounded local reader. Use a dedicated low-privilege process or sandbox
if your application handles packages supplied alongside hostile filesystem access.

## Filesystem and parsing controls

- Paths are anchored under an explicit root. The loader checks the root's
  ancestors and the skill and resource paths it opens.
- POSIX traversal uses open directory descriptors and relative `os.open` calls
  with no-follow flags. File type, identity, link count and bounds are checked
  before bytes are returned.
- Windows traversal uses native directory handles and checks each opened
  component for reparse points, including junctions. Handles are held during
  reads and do not grant other handles write or delete sharing. Roots must
  be on a local drive-letter volume.
- Resource paths reject traversal, alternate data stream syntax, device names
  and hidden paths. Several common credential and database file names are
  blocked as an additional guard. Any otherwise permitted resource can still
  contain secrets.
- Files must be regular and single-linked. The reader caps actual bytes read as
  well as checking the initial file size. YAML restrictions in both modes include
  duplicate-key, explicit-tag, anchor, alias, merge, depth and node checks.
- The manifest digest is compared again on each load. Rediscover if a manifest
  changes. Resource contents can change independently of the manifest.

## Operating assumptions

Use local filesystems and prevent other untrusted processes from rewriting roots
or changing mounts. A POSIX directory descriptor pins an object even if another
process moves that directory. Same-device bind mounts can be indistinguishable
from ordinary directories. Filesystem and driver behavior, privileged changes,
concurrent writes to regular files on POSIX, and availability under hostile
local filesystem activity are outside the guarantee. Keep roots separate from
credential stores, backups, and application configuration.

The package does not scan for prompt injection or secrets in returned content.
YAML parsing is synchronous and the limits bound input size and structure, without
a wall-time guarantee. Content may be malformed or deceptive within those limits.

## Reporting

Use [GitHub's private vulnerability reporting form](https://github.com/HARSHBANSAL2007/skillmd-loader/security/advisories/new)
to report security issues. Include the version, platform, filesystem and a
minimal synthetic reproduction. Avoid attaching real skills, credentials, full
local paths or private configuration.
