# Configuration Engine Roadmap

This roadmap records the major milestones in the development of Configuration Engine and identifies areas for possible future development.

## Version 0.1 — Initial Application

The initial release established the core Configuration Engine application and its primary capabilities.

- Command-line and terminal user interfaces.
- Device discovery and inspection.
- Device snapshots and configuration analysis.
- Profile capture, comparison, and application.
- Profile listing, renaming, and deletion.
- Persistent application configuration and credential management.
- Configuration migration and protected file handling.
- Application locking to prevent multiple instances.
- Automated testing and static code-quality checks.
- Initial user and developer documentation.

## Version 0.2 — Installation and Distribution

Improved the installation experience and made Configuration Engine easier to install, launch, and maintain.

- Windows bootstrap installation.
- Windows launcher and desktop shortcut.
- Linux bootstrap installation and launcher.
- Separate standard and development installation workflows.
- Documented installation procedures for Windows and Linux.
- Documented update procedures for existing installations.

## Version 1.0 — Maturity and Stability

A major development effort focused on making Configuration Engine more dependable, maintainable, and ready for continued development and public use.

- Extensive testing and verification.
- Bug fixes and reliability improvements.
- Major architectural restructuring and code refactoring.
- Improved error handling and resource management.
- Refinement of the command-line and terminal interfaces.
- Expanded user and developer documentation.
- Improved profile management, including partial profiles.
- Continued improvements to maintainability and code quality.

Version 1.0 represents the transition from an initial working application to a more mature and dependable configuration-management tool.

## Future Directions

The following are potential areas for future development. They are not commitments to a particular release or schedule.

### Additional Backends

Implement additional device-management backends using the existing `Backend` protocol.

The protocol provides an established interface for introducing other technologies without requiring changes to the core engine.

### Community-Contributed Model Profiles

Explore a proposed GitHub-hosted community profile repository.

The goal would be to allow users to contribute and obtain profiles for supported devices, making useful configurations easier to share.

---

*The roadmap will evolve as the project develops and priorities become clearer.*
