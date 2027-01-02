# Configuration Engine

Configure one device exactly the way you want. Capture that configuration as a profile. Apply it to other similar devices.

Configuration Engine is a deterministic configuration management tool for home automation devices.

Rather than manually configuring every similar device through Zigbee2MQTT, Configuration Engine lets you capture a known-good configuration once and reuse it.

Configuration Engine does not create configurations; it reproduces known-good configurations. Device-specific editing belongs in Home Assistant or Zigbee2MQTT.

## Current Status

Version 1.0.3 is a stable release.

Configuration Engine has been developed and tested on Windows 11 and Ubuntu Linux 26.04 with:

- Home Assistant
- Zigbee2MQTT
- The Mosquitto MQTT broker

Other MQTT brokers or deployment arrangements may work, but they have not been tested as part of this release.

Configuration Engine communicates with Zigbee2MQTT through MQTT. It does not replace Zigbee2MQTT or provide a general-purpose interface for changing individual device settings.

## What It Does

Configuration Engine can:

- Discover devices through Zigbee2MQTT.
- Display device information.
- Capture a device's current configuration as a profile.
- Analyze device configuration.
- Compare a device with a profile.
- Compare profiles.
- Apply a profile to another device.
- Verify the resulting configuration against observed device state.
- Create partial profiles from existing profiles.
- List available profiles.
- Rename profiles.
- Delete profiles.
- Refresh the device list.

The goal is repeatable configuration rather than ad-hoc device editing.

## Requirements

- Windows 11 or Linux.
- Python 3.14 or newer.
- Git.
- A working Zigbee2MQTT installation.
- MQTT access to the Zigbee2MQTT broker.

The tested environment is Home Assistant using Zigbee2MQTT with the Mosquitto MQTT broker.

## First-time Installation

### Windows

#### Standard Installation

1. Install Python 3.14 or newer.  Python can be found in the Microsoft Store as "Python Install Manager" or at https://www.python.org/downloads/windows/ by clicking on "Latest Python Install Manager".  Note that python commands may be invoked with py instead of python.

2. Git for Windows can be installed from https://git-scm.com/install/windows.  Click on Git for Windows, usually Git for Windows/x64 Setup.

3. Open PowerShell (type powershell in Search) and change to the directory where you want Configuration Engine installed.

   For example:

   ```text
   cd "D:\Applications"
   ```

4. Download the installer:

   ```text
   Invoke-WebRequest -Uri "https://raw.githubusercontent.com/SoundOfMind/configuration_engine/main/bootstrap_ce.ps1" -OutFile ".\bootstrap_ce.ps1"
   ```

5. Run the installer:

   ```text
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\bootstrap_ce.ps1"
   ```

The installer creates the `configuration_engine` directory in the current directory, creates the Python virtual environment, installs Configuration Engine and its dependencies, and creates a Configuration Engine shortcut on the Windows Desktop.

No administrator privileges are required. The installer does not permanently change the PowerShell execution policy.

#### Development Installation

Complete the Standard Installation above first.

From the Configuration Engine repository directory, install the development dependencies:

```text
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

This adds development tools, including pytest, Ruff, and mypy, to the existing installation.

### Linux

#### Standard Installation

1. Install Git and Python 3.14 or newer:

   ```text
   sudo apt update
   ```

   ```text
   sudo apt install git python3 python3-venv python3-pip
   ```

2. Choose a directory inside your home directory where you want Configuration Engine installed. The default installation directory is `~/configuration_engine`. Starting from a subdirectory such as `~/Applications` may be a better choice.

3. Open a terminal in the chosen installation directory.

4. Download [bootstrap_ce.sh](https://raw.githubusercontent.com/SoundOfMind/configuration_engine/main/bootstrap_ce.sh) into that directory.

5. Run the installer:

   ```text
   bash bootstrap_ce.sh
   ```

The installer clones the repository into a new `configuration_engine` directory, creates the Python virtual environment, installs Configuration Engine and its dependencies, and creates an application menu entry. It also creates a Desktop shortcut if a Desktop directory is available.

The installation directory must be inside your home directory, writable, and must not already contain a `configuration_engine` file or directory. No administrator privileges are required.

#### Development Installation

For a new development installation, run the bootstrap installer with the `--dev` option instead:

```text
bash bootstrap_ce.sh --dev
```

If Configuration Engine is already installed, you can add or refresh the development dependencies from the repository root:

```text
bash install_ce.sh --dev
```

This adds development tools, including pytest, Ruff, and mypy, to the existing installation.

## Updating an Existing Installation

Close Configuration Engine before updating.

Update the source code and then refresh the installation as described below. Your configuration data, credentials, and profiles are stored separately from the program files.

### Windows

From the existing repository root:

For a standard installation:

```text
git pull
```

```text
.\.venv\Scripts\python.exe -m pip install -e .
```

```text
.\install_ce.ps1
```

For a development installation:

```text
git pull
```

```text
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

```text
.\install_ce.ps1
```

The Python installation command updates Configuration Engine and its dependencies. Running `install_ce.ps1` refreshes the Desktop shortcut and its icon.

### Linux

From the existing repository root:

For a standard installation:

```text
git pull
```

```text
bash install_ce.sh
```

For a development installation:

```text
git pull
```

```text
bash install_ce.sh --dev
```

The Linux installer refreshes the virtual environment, updates the application installation, and refreshes desktop integration.

## Starting Configuration Engine

### Windows

For a normal installation, use the Configuration Engine Desktop shortcut.

You can also start the application from the repository root:

```text
.\.venv\Scripts\python.exe -m configuration_engine.tui
```

### Linux

Use the Configuration Engine application menu entry or Desktop shortcut.

From the repository root, you can also start the application with:

```text
./run_ce.sh
```

## First-time Setup

On first startup, Configuration Engine asks where it should store its configuration files.

The default Windows location is:

```text
%LOCALAPPDATA%\configuration_engine
```

On Linux, the default location is:

```text
~/configuration_engine
```

You may select another configuration directory during setup.

### Home Assistant Connection

Configuration Engine first establishes a connection to Home Assistant.

Automatic discovery searches for the Home Assistant service advertised on your local network. If discovery succeeds, Configuration Engine displays the discovered address and verifies that Home Assistant responds.

If automatic discovery is unsuccessful, you can retry discovery or enter the connection details manually.

Manual configuration requires:

- **IP address:** Home Assistant IPv4 or IPv6 address.
- **HTTP port:** Home Assistant web interface port.

### MQTT Connection

Configuration Engine then asks for the MQTT connection details used to communicate with Zigbee2MQTT:

- **MQTT host:** Address of the MQTT broker.
- **MQTT port:** MQTT broker port (typically `1883`).
- **MQTT username:** Username configured for MQTT access.
- **MQTT password:** Corresponding password.

The verified Home Assistant address is initially used as the MQTT host. You can change it if your MQTT broker is located elsewhere.

Use **Test Connection** to verify that the MQTT broker is accessible and the Zigbee2MQTT bridge is online.

Continuing to the next step also tests the MQTT broker connection.

Configuration Engine displays a summary of the selected configuration directory and connection settings before saving.

For a typical Home Assistant/Zigbee2MQTT installation, the MQTT username and password can be found in the Zigbee2MQTT `configuration.yaml` file. Open that file using your Home Assistant file editor and copy the credentials into the corresponding Configuration Engine fields.

The MQTT port is typically `1883` in the tested configuration.

Configuration Engine stores configuration and credentials separately:

```text
config.yaml
credentials.yaml
profiles/
```

The MQTT password is not stored in `config.yaml`.

Configuration files and credentials are protected as read-only files by Configuration Engine.

The `program setup` command can be used later to change the configuration directory and connection settings.

## Using Configuration Engine

The normal workflow is:

1. Configure one device using Zigbee2MQTT.
2. Use Configuration Engine to inspect and analyze the device.
3. Capture the device configuration as a profile.
4. Use that profile as the known-good base configuration for similar devices.
5. Apply the profile to another device.
6. Make any device-specific adjustments in Zigbee2MQTT.
7. Capture a device's profile when a useful variation is established.

Configuration Engine does not attempt to replace the normal Zigbee2MQTT interface for individual device settings.

### Profiles

Profiles contain the configuration values that Configuration Engine uses when comparing or applying configurations.

Profiles are intended to be reusable. Give them descriptive names that identify their purpose.

For example, a base profile can represent the configuration you want to use for a particular device model. A second profile can represent a variation for a particular installation or use case.

Profiles are ordinary YAML files and can be backed up or shared.

#### Partial Profiles

A partial profile contains a selected subset of the parameters from another profile. Partial profiles retain the manufacturer and model information from the source profile.

To create one, select an existing profile, choose the parameters you want to retain, and save the selection under a new profile name.

Partial profiles are identified in the profile listing by a purple `P` marker. The profile name retains the default text color.

Partial profiles are useful when you want to apply only certain settings without changing other device parameters.

They are applied in exactly the same way as any other profile.

## Device Analysis

The `device analyze` command examines a device and provides recommendations about which properties should be considered part of its configuration.

This is particularly useful when working with a device model that has not previously been encountered by Configuration Engine.

## Applying Profiles

Applying a profile changes device configuration through Zigbee2MQTT.

Use care when selecting the target device and profile.

Only properties included in the selected profile are considered for application. This is particularly useful with partial profiles, which allow selected settings to be applied without changing unrelated properties.

Some device properties may be identified as preserved rather than included in a profile. For example, if Analyze recognizes a 3-way switch setting as a preserved property, Configuration Engine will avoid including it in the captured profile.

After applying a profile, Configuration Engine reads the device state again and verifies the resulting values. A write acknowledgement alone is not considered verification.

If a device-specific property needs adjustment, make that change through Zigbee2MQTT.

## In-application Help

Configuration Engine includes help directly in the TUI.

Press `?` to open Help when the application is in a state that permits it. Help is not opened while an operation is executing.

Basic navigation:

- Arrow keys — move within the active list.
- Enter — select the highlighted item.
- Tab / Shift-Tab — switch between Devices and Commands or navigate buttons.
- Esc — go back or cancel.
- `?` — open Help.

Press `R` to refresh the device list after adding or renaming a device in Zigbee2MQTT.

The in-application Help screen includes navigation instructions, available commands, setup guidance, and examples of common workflows.

## Current Limitations

Version 1.0.3 is intentionally limited.

- Windows 11 and Ubuntu Linux 26.04 are the only tested operating systems.
- Other MQTT brokers and deployment arrangements have not been tested.
- Configuration Engine currently focuses on Zigbee2MQTT.
- Individual device settings are still managed through Zigbee2MQTT.
- Device-specific behavior may require analysis and manual adjustment.
- Additional device models and configuration behavior will continue to be evaluated as the project develops.

## Feedback and Contributions

Feedback, bug reports, and suggestions are welcome. If you find Configuration Engine useful, we'd love to hear about your experience.

You can report issues, ask questions, or share suggestions through [GitHub Issues](https://github.com/SoundOfMind/configuration_engine/issues) and [GitHub Discussions](https://github.com/SoundOfMind/configuration_engine/discussions).

Contributions are also welcome, particularly from developers interested in expanding Configuration Engine beyond its current tested environment.

## Contributing

Testing and contributions are welcome, particularly from developers who can help expand Configuration Engine beyond the current tested environment.

Areas of interest include:

- macOS support.
- Additional MQTT brokers.
- ZHA (Zigbee Home Automation).
- Matter.
- Z-Wave.
- Additional device models and profiles.

If you use Configuration Engine in one of these environments, testing reports and implementation contributions are welcome.

The project is designed so that device ecosystems can be supported through backend implementations rather than being tightly coupled to one interface.

## Development

See [DEVELOPMENT.md](DEVELOPMENT.md) for development environment setup, project structure, development practices, Git workflow, and quality checks.

## License

Configuration Engine is released under the MIT License. See [LICENSE](LICENSE).
