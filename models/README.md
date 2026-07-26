# Eco-Loop Building Models

## Directory Purpose
Place your EnergyPlus Input Data Files (`.idf`) and weather files (`.epw`) here.

## Required Files

### `baseline.idf`
The **unmodified** reference building model. This serves as the control case
against which the AI-optimized simulation is compared.

**Recommended Source**: [DOE Commercial Reference Buildings](https://www.energycodes.gov/prototype-building-models)
- Download a "Medium Office" or "Small Office" prototype for your climate zone.
- Ensure the `.idf` version matches your installed EnergyPlus version (e.g., v24.1).

### `modified.idf`
A copy of `baseline.idf` with the following **mandatory additions** to expose
variables and actuators to the Python API:

```
! --- Add to the bottom of the .idf file ---

! Expose Zone Temperature as a readable Output:Variable
Output:Variable, *, Zone Mean Air Temperature, Timestep;

! Expose HVAC energy demand
Output:Variable, *, Facility Total HVAC Electricity Demand Rate, Timestep;

! Expose Zone Humidity for PMV calculation
Output:Variable, *, Zone Mean Air Humidity Ratio, Timestep;

! Enable EMS (Energy Management System) for actuator control
EnergyManagementSystem:Actuator,
    Cooling_Setpoint_Override,    !- Name
    Zone 1,                        !- Actuated Component Unique Name
    Zone Temperature Control,     !- Actuated Component Type
    Cooling Setpoint;             !- Actuated Component Control Type
```

### `weather.epw`
The EnergyPlus Weather file for your building's climate zone.

**Download from**: [climate.onebuilding.org](https://climate.onebuilding.org/)

## Quick Start
1. Download a DOE reference building `.idf`
2. Copy it as `baseline.idf` (untouched) and `modified.idf` (with additions above)
3. Download a matching `.epw` weather file
4. Run `python main.py` from the project root
