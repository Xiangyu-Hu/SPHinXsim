# Simulating thermo-fluid coupling with SPHinXsim

In this tutorial, we will demonstrate how to simulate thermo-fluid coupling using SPHinXsys.
The simulation involves a viscous fluid flow that interacts with a solid boundary,
where heat transfer occurs between the fluid and the solid.

## Global Resolution

In this simulation, other than define `global_resolution` directly with a float point value, is was defined by `characteristic_length_particles`,
which refers to the characteristic length and set the total number of particles along that length.

## Multi polygon shape with binary operations

In this 2d simulation, the each body shapes can be defined by a multi-polygon shape, which is constructed by using binary operations on several simple shapes.
Note that, the solid body shape should be subtracted by the region occupied by the fluid body shape, the latter should be extend slightly, to ensure that the occupied region is completely removed.

## Viscous fluid flow

There are two ways to define the viscous fluid flow in SPHinXsim.
The first directly set the value of `viscosity` when define a fluid body.
The second is to define it by using `Reynolds number`,
which is a dimensionless quantity that characterizes the flow regime of the fluid.
Therefore, in the second case, the `viscosity` is not directly defined by
by computing the characteristic velocity, characteristic length and fluid density.

## Thermal properties

In SPHinXsim, the thermal properties of the fluid and solid are defined in the `thermal_properties` section of the JSON file.
If a body is usual thermal body, the `thermal_properties` entry is usually:

```json
"thermal_properties": {
  "thermal_conductivity": 1.0e-2,
  "volumetric_heat_capacity": 1.0,
  "contact_body": [
    {
        "body_name": "InsertBody",
        "thermal_boundary": "Robin",
        "thermal_conductivity": 0.01
    }
  ]
}
```

For `Dirichlet` boundaries, only `body_name` and `thermal_boundary` are needed.
For `Neumann` boundaries, provide `thermal_flux` instead:

```json
{
  "body_name": "WallBoundary",
  "thermal_boundary": "Neumann",
  "thermal_flux": 0.01
}
```

The `thermal_boundary` entry supports `Dirichlet`, `Neumann`, and `Robin`.
`thermal_flux` is required only for `Neumann`; `thermal_conductivity` is required
only for `Robin`.

## In- and outflow boundary conditions

In this simulation, the inflow and outflow boundary conditions are defined in the entry `fluid_boundary_conditions`, as shown below:

```json
"fluid_boundary_conditions": [
    {
      "body_name": "WaterBody",
      "oriented_box": "Inlet",
      "type": "bi_directional",
      "velocity": {
        "profile": "parabolic",
        "relaxation_rate": 0.1,
        "max_speed": 1.0,
        "channel_height": 0.4,
        "startup": {
          "type": "exponential",
          "time_constant": 0.2
        }
      }
    },
    {
      "body_name": "WaterBody",
      "oriented_box": "Outlet",
      "type": "bi_directional",
      "pressure": 0.0
    }
  ]
```

Note that in SPHinXsim, the inflow and outflow boundary conditions can be defined as `bi_directional`, which allows for flow in both directions.
In this case, the inflow boundary condition is defined with a parabolic velocity profile, while the outflow boundary condition is defined with a constant pressure. The imposed velocity profile can be relaxed to the target velocity with a specified relaxation rate, typically 0.1, which is useful to prevent sudden startup. Also note that the entry `startup` can be used to define the startup behavior, i.e. the target velocity profile is only fully impose after the startup process, which can be either `exponential` or `linear`, with a specified time constant.

## Initial conditions

In this simulation, the initial conditions are defined in the entry `initial_conditions`, as shown below:

```json
  "initial_conditions": [
    {
      "body_name": "WallBoundary",
      "assignments": [
        {
          "region": "UpperWall",
          "variable": { "real_type": "Temperature" },
          "value": 40.0
        },
        {
          "region": "LowerWall",
          "variable": { "real_type": "Temperature" },
          "value": 20.0
        }
      ]
    },
    {
      "body_name": "WaterBody",
      "assignments": [
        {
          "variable": { "real_type": "Temperature" },
          "value": 20.0
        }
      ]
    }
  ]
```

Here, the initial temperature of the upper wall is set to 40.0, while the lower wall and the fluid are set to 20.0. The `region` entry, which refers the oriented box defined in the `geometry` section of the JSON file,
can be used to specify a specific region of the body to apply the initial condition, while the `variable` entry specifies the type of variable being assigned, in this case, `Temperature`.

