<p align="center">
  <img src="https://github.com/user-attachments/assets/b430eac3-5971-4d6e-83e1-d216cddf8600">
</p>


# Panasonic MirAIe for Home Assistant

This fork of [rkzofficial/ha-miraie-ac](https://github.com/rkzofficial/ha-miraie-ac) supports air conditioners and WH-101 water heaters on the same MirAIe account. It routes each appliance's messages to its own handler. A malformed update or an unsupported appliance no longer stops the AC listener.

## Water heater

- Choose **Manual** in **Control mode** to disable the enabled timers and keep their settings in Home Assistant. The main temperature control sends a direct setpoint (`whtmp`) in whole degrees from 30 to 75 °C. **Heating mode** selects Eco, Regular or Quick Heat for manual operation. Neither control sends a power command or changes the saved schedule.
- Choose **Scheduled AM**, **Scheduled PM** or **Scheduled AM + PM** to enable exactly those timers. Check their settings first. The required slots are validated before a switch begins, and each change waits for a device report. If a switch stops partway through, check both timers before retrying. Switching to Manual leaves the timers off until you explicitly enable them.
- The selectors reflect reported device state. If a timer is enabled, choose Manual before changing the live temperature or heating mode. To change the scheduled temperature instead, edit the corresponding timer target.
- Each AM and PM timer has a switch, time picker, temperature input and status sensor. While a timer is off, edits are saved locally in Home Assistant. A cleared slot needs both a time and a target before it can be enabled. Review both before switching it on.
- The controls show saved settings with `saved_locally: true` when a disabled timer has a local copy. The status sensor shows the actual device report, which can be midnight and zero after disabling a timer. Enabling the timer sends the saved schedule. Edits to an enabled timer go to the device immediately.
- Device writes wait up to 15 seconds for a matching report. A timeout means the result is unknown. Check the appliance before retrying. There is no automatic fallback to changing a schedule.
- Temperature, heating, mode, faults, connectivity, signal strength, last report and last command update over MQTT. Energy sensors report daily, weekly and monthly totals. Per-session energy is unavailable.
- The integration preserves each timer's reported heating mode separately from the manual setting.

## Upgrading

This fork uses the same `miraie` integration domain. Back up the old component and use only one installation source. Installing an upstream update over the fork replaces its changes. Existing AC IDs and energy sensors are retained. The old water heater climate and display entities may remain unavailable in the registry. Point automations at the new water heater entity. No appliance commands run on startup.

## Testing

Run the offline tests using Python 3.14 in a virtual environment.

```sh
python -m pip install homeassistant==2026.10.4 miraie-ac==1.1.2 'aiomqtt>=2.0.1'
python -m unittest discover -s tests -v
```

## Installation

### Method 1: Using [HACS](https://hacs.xyz)

1. Open your Home Assistant UI.
2. Go to "HACS" (Home Assistant Community Store).
3. Click the three dots in the upper right corner and select "Custom repositories".
5. Under "Add custom repository", enter:
    - **URL:** `https://github.com/navjottomer/ha-miraie-ac`
    - **Category:** Integration
6. Click "Add".
7. Go back to the "Home Assistant Community Store" search in HACS.
8. Search for "MirAIe" in the search bar.
9. You should see the MirAIe integration listed.
10. Click "Install" and follow any prompts to complete the installation.

### Method 2: Manual Installation

1. Using the tool of choice open the directory (folder) for your HA configuration (where you find `configuration.yaml`).
2. If you do not have a `custom_components` directory (folder) there, you need to create it.
3. In the `custom_components` directory (folder) create a new folder called `miraie`.
4. Download _all_ the files from the `custom_components/miraie/` directory (folder) in this repository.
5. Place the files you downloaded in the new directory (folder) you created.
6. Restart Home Assistant.

## Configuration

### Step 1: Create a account for the Panasonic MirAIe App
1. Download the [Panasonic MirAIe App](https://play.google.com/store/apps/details?id=com.panasonic.in.miraie&hl=en_IN&gl=US).
2. Fill the form to create a new account.
3. Collect the username(e.g. email or phone) and password for the later steps.

### Step 2: Add MirAIe Integration to Home Assistant
1. Open your Home Assistant UI.
2. Navigate to "Settings" -> "Device & Services".
3. Click on the "+ Add Integration" icon to add a new integration.
4. Search for "MirAIe" in the integration search bar and select it.

### Step 3: Enter username and password for the MirAIe App
1. Enter your `username` and `password` in the appropriate fields.
    - use the country code for the phone number e.g. `+91XXXXXX`
2. Submit the form.

## Caveats

NOTE: The primary functions of the integration (reading / writing the AC state) use ```cloud_push```, while the energy consumption sensor entities are updated using ```cloud_polling```.

## Logs

Logs can be enabled in Home Assistant as follows

```
logger:
  ...
  logs:
    ...
    custom_components.miraie: debug
    ...
```
