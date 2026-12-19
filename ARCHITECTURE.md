# Configuration Engine — Architecture

## 1. Overview

Configuration Engine (CE) manages device configuration by comparing desired settings with actual device state and applying only the changes required.

The central design principle is simple:

**Determine what needs to change, make only those changes, and verify the result.**

Configuration Engine separates user interaction, configuration management, device operations, and backend communication. This separation keeps the application independent of a particular device-management technology while providing a consistent approach to configuration.

## 2. High-Level Architecture

```text
                         User
                          |
              +-----------+-----------+
              |                       |
              v                       v
          TUI (Textual)          CLI (Typer)
              |                       |
              +-----------+-----------+
                          |
                          v
                 ConfigurationEngine
                          |
          +---------------+----------------+
          |               |                |
          v               v                v
     Device Access   Profile Operations  Analysis
          |               |                |
          |          +----+----+           |
          |          |         |           |
          |          v         v           |
          |    Profile     ProfileApplier  |
          |    Compare          |          |
          |                     |          |
          v                     |          |
   Backend Protocol <-----------+          |
          |                                |
          v                                |
  Zigbee2MqttBackend                       |
          |                                |
          v                                |
  Zigbee2MqttClient                        |
          |                                |
          v                                |
         MQTT                              |
          |                                |
          v                                |
     Zigbee2MQTT                           |
          |                                |
          v                                |
    Zigbee Devices                         |
          |                                |
          v                                |
   Device Snapshot                         |
          |                                |
          +-----------> Device Compare <---+
```

This diagram represents the principal execution path. Configuration files, credentials, and profile storage are handled by their respective components.

### Configuration Engine

`ConfigurationEngine` provides the central application interface. It coordinates:

- Device discovery and device information.
- Device snapshots.
- Profile capture and comparison.
- Profile application.
- Device analysis and recommendations.
- Device manufacturer compliance.

The engine receives a backend implementation through the `Backend` protocol. Backend-specific communication is delegated to an adapter.

### Profile Application

Profile application follows a determine, apply, and verify process:

1. Read the current device configuration.
2. Validate the profile against the target device.
3. Determine which properties differ.
4. Write only properties requiring changes.
5. Read the device state again.
6. Compare observed state with desired state.
7. Report the result.

`ProfileApplier` performs the property writes and verification. It does not request user confirmation.

The TUI handles confirmation, progress display, and final results. The CLI provides a separate interaction path.

### Backend Communication

The `Backend` protocol defines the operations required by Configuration Engine:

- `snapshot()` — Retrieve current device state.
- `devices()` — Discover available devices.
- `info()` — Retrieve device information.
- `definition()` — Retrieve device definitions and property metadata.
- `set_property()` — Change a device property.

The current implementation uses `Zigbee2MqttBackend`, which communicates through `Zigbee2MqttClient` over MQTT.

The adapter translates Zigbee2MQTT device information, definitions, and property responses into Configuration Engine domain objects.

The architecture permits additional backends to be implemented without requiring the engine to depend on their underlying technologies. Currently, Zigbee2MQTT is the implemented backend.

## 3. Architecture Principles

### Single Responsibility

Each component has a clearly defined responsibility.

Examples include:

- `ConfigurationLoader` handles application configuration persistence.
- `ProfileRepository` handles profile persistence.
- `ProfileApplier` applies and verifies profile changes.
- `Zigbee2MqttBackend` handles backend-specific device operations.
- Parsers translate backend data into application models.

### Backend Independence

The core engine depends on the `Backend` protocol rather than a specific device-management technology.

Backend adapters translate native operations and data into canonical Configuration Engine objects.

Zigbee2MQTT is the current implementation. Additional backends can be introduced by implementing the protocol.

### Canonical Properties

The engine uses canonical property names rather than depending on backend-specific naming conventions.

Adapters are responsible for translating native property names into the names used by Configuration Engine.

Snake case is preferred where practical.

### Deterministic Operations

Core comparison and filtering operations should produce consistent results for identical inputs.

These operations should not perform device communication or modify device state.

### Declarative Configuration

Profiles describe desired settings.

Snapshots describe observed settings.

Metadata describes device properties and capabilities.

The application determines the differences between desired and observed state.

### Determine Before Apply

The engine identifies differences before making changes.

Only properties requiring changes are written. User interfaces provide confirmation where appropriate, while the engine handles execution and verification.

### One Source of Truth

Each category of information has an authoritative source:

- Application settings come from application configuration.
- Device capabilities come from device metadata.
- Desired settings come from profiles.
- Actual settings come from live device snapshots.
- Manufacturer compliance is derived from discovered device inventory.

Derived information should not become an independent source of truth.

### Immutable Domain Objects

Core domain models use frozen dataclasses where appropriate.

This prevents reassignment of model attributes and helps maintain predictable application behavior. Frozen dataclasses do not necessarily make nested collections immutable.

### Separate Models

Different concepts have separate representations:

- Configuration is not a profile.
- A profile is not metadata.
- Metadata is not a live device.
- A snapshot is not a profile.

Keeping these concepts separate reduces coupling and makes the system easier to maintain.

## 4. Domain Model

Configuration Engine separates application configuration, device information, metadata, desired settings, and observed device state.

```text
Configuration Engine
|
+-- Application Configuration
|   +-- Configuration
|   +-- Backend Configuration
|   +-- Home Assistant Configuration
|   +-- MQTT Configuration
|   +-- Credentials
|
+-- Device Inventory
|   +-- DeviceSummary
|   +-- DeviceInfo
|   +-- DeviceCompliance
|
+-- Device Metadata
|   +-- DeviceDefinition
|       +-- DeviceProperty
|
+-- Profiles
|   +-- Profile
|       +-- Manufacturer
|       +-- Model
|       +-- Version
|       +-- Property Values
|
+-- Device State
    +-- DeviceSnapshot
        +-- Backend
        +-- Device ID
        +-- Model
        +-- Property Values
```

These models represent distinct concepts and should not be treated as interchangeable.

### Application Configuration

Contains the settings required to operate Configuration Engine, including backend selection, connection settings, credentials, defaults, and configuration paths.

### Device Inventory

Identifies devices discovered by the active backend.

`DeviceSummary` contains basic device information such as friendly name, IEEE address, manufacturer, model, and firmware.

`DeviceInfo` provides additional device information, including network address, power source, device type, and interview state.

`DeviceCompliance` identifies whether devices sharing a model ID report a consistent manufacturer. This information is derived from the discovered inventory.

### Device Metadata

`DeviceDefinition` describes a device model and its available properties.

`DeviceProperty` describes an individual property, including its name, type, access, category, description, unit, and available values.

Metadata is obtained through the backend and supplemented by the built-in `PropertyCatalog`.

### Profiles

A `Profile` contains desired property values associated with a manufacturer and model.

Profiles can be captured from devices or created and modified by users.

A partial profile is an ordinary profile containing a selected subset of property values. It retains the source profile's manufacturer and model information and is applied using the same process as any other profile.

### Device State

`DeviceSnapshot` represents observed device state at a particular time.

It contains the backend, device identifier, model, and property values reported by the device.

## 5. Terminology

**Configuration**

Settings required by Configuration Engine to operate, including backend selection, connection information, credentials, file locations, and timeouts.

**Credentials**

Authentication information used to connect to external services. Credentials are stored separately from the main application configuration.

**Metadata**

Information describing device models and their properties, including property names, descriptions, types, units, access permissions, and available values.

**Profile**

A collection of desired settings associated with a manufacturer and model. Profiles can be captured from devices or created and modified by users.

Examples might include Bedroom, Nightlight, Movie Mode, or Vacation.

**Partial Profile**

An ordinary profile containing a selected subset of property values from a source profile. It retains manufacturer and model information and uses the same application process as other profiles.

**Device**

A physical device installed in the home.

**Device Inventory**

The collection of devices discovered by the active backend. Each inventory entry includes basic device identification information.

**Device Information**

Additional information about a discovered device, including network address, power source, type, and interview state.

**Device Definition**

The metadata describing a device model and the properties it exposes.

**Snapshot**

A representation of observed device state at a particular time. A snapshot contains the property values reported by the backend.

**Device Compliance**

Manufacturer consistency information derived from the discovered inventory. If devices sharing a model ID report different manufacturers, that model is considered noncompliant. Automatic profile manufacturer normalization is avoided when the manufacturer is ambiguous.

**Difference**

The difference between desired and observed property values. Differences are used to determine which properties require changes.

**Analysis**

An evaluation of device properties that produces recommendations, including whether properties should be included or excluded, confidence levels, and reasons.

## 6. Storage Philosophy

Configuration Engine uses human-readable YAML files rather than a database for its application configuration, credentials, and profiles.

This approach provides:

- Readability and manual inspection.
- Version control compatibility.
- Easy backup and restoration.
- Portability between installations.
- The ability to share and review configuration files.

### Storage Locations

| File or Directory | Purpose |
|---|---|
| `config.yaml` | Application configuration, backend settings, connection information, defaults, and discovered MQTT GET-property mappings. |
| `credentials.yaml` | MQTT authentication credentials, stored separately from application configuration. |
| `profiles/` | Individual saved profiles. |
| `location.yaml` | Identifies the active configuration directory. |
| `configuration_engine.lock` | Application-level lock file. |

The default application directory is under the user's local application data directory when available, with a home-directory fallback.

The active configuration directory can be changed through the location mechanism.

### Persistence and Protection

Configuration and credentials are stored separately so that sensitive authentication information is not mixed with ordinary application settings.

Configuration files are protected through read-only permissions outside controlled updates.

Configuration persistence includes:

- File locking.
- Version validation and migration.
- Backup creation before configuration changes.
- Temporary files and atomic replacement.

Credentials are also protected as read-only files and use temporary files and atomic replacement when updated.

Profiles are managed by `ProfileRepository`, which provides reading, writing, listing, renaming, and deletion. Profile persistence includes validation, version migration, and atomic replacement during writes.

Device metadata is obtained through the backend rather than maintained as a complete file-based metadata repository. The built-in `PropertyCatalog` supplies additional information for selected known properties.

## 7. Future Directions

### Additional Backends

Implement additional device-management backends using the existing `Backend` protocol.

The protocol provides an established interface for introducing other technologies without requiring changes to the core engine.

### Community-Contributed Model Profiles

Explore a proposed GitHub-hosted community profile repository.

The goal would be to allow users to contribute and obtain profiles for supported devices, making useful configurations easier to share.

This is a proposed feature, not an existing capability.

## 8. Design Philosophy

Configuration Engine is developed around a few guiding principles:

- Build one green step at a time.
- Prefer experiments over assumptions.
- Trust, but verify.
- Keep the public API simple.
- One source of truth.
- Separate responsibilities.
- Eat spaghetti. Don't write it.

## 9. Public Interface

Configuration Engine provides a command-line interface (CLI) and a text-based user interface (TUI).

Both interfaces use the central `ConfigurationEngine` rather than implementing separate device-management logic.

### CLI Commands

Current CLI commands include:

| Command | Purpose |
|---|---|
| `version` | Display the application version. |
| `devices` | List discovered devices. |
| `info` | Display device information. |
| `snapshot` | Capture current device state. |
| `capture` | Create a profile from device settings. |
| `compare` | Compare desired and current settings. |
| `apply` | Apply a profile to a device. |
| `profiles` | List available profiles. |
| `rename` | Rename a profile. |
| `delete` | Delete a profile. |
| `analyze` | Analyze device properties and recommendations. |

### Exception Handling

Exceptions are raised by the layers where errors originate.

- Domain and infrastructure components raise exceptions when operations cannot be completed.
- Exceptions generally propagate to the user-facing interface.
- The CLI and TUI handle errors and report them to the user.

Error handling remains close to the interface responsible for communicating the failure.
