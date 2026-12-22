# Security policy

## Reporting a vulnerability

Email [Liraz Siri](mailto:liraz@liraz.org) privately if you suspect a security
issue in LibreSBX. Examples include a guest accessing host files or credentials
without permission, or a guest commit changing the host checkout during sync.

Please include the following details when available.

- The LibreSBX version or commit, host OS, and Microsandbox version
- A minimal example with the command, relevant settings, and any host paths
  you explicitly shared with the guest
- What you expected, what happened, and the potential impact

Use dummy credentials and remove secrets, private paths, and sensitive data
from logs and examples. Keep the report out of public issues and pull requests.
Please coordinate disclosure with the maintainer so affected users have a
chance to apply a fix or workaround.
