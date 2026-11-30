# Overview of Theoretical Background

SPHinXsim runs on top of the [SPHinXsys](https://github.com/Xiangyu-Hu/SPHinXsys) multi-physics C++ library, using meshless Lagrangian Smoothed Particle Hydrodynamics (SPH) for fluid dynamics, continuum solid mechanics, and coupled fluid–structure interactions.

## Topics

* **[Physical Models](theoretical-background-physical-models.md)** — Total Lagrangian hyperelastic (neo-Hookean) solid formulation, Updated Lagrangian solid conservation laws, corotational objective stress updates, $J_2$ (von Mises) plasticity with linear isotropic hardening, and accumulated equivalent plastic strain driving ductile damage.
* **[SPH Methods](theoretical-background-sph-methods.md)** — Kernel gradient approximations, zero- and first-order consistency conditions, Kernel Gradient Correction (KGC) for non-conservative forms, particle relaxation, and Oger et al. conservative gradient correction.

---

## References

* **Borja (2013)**: Borja, R. I., *Plasticity: Modeling & Computation*, Springer, 2013.
* **Caleyron et al. (2012)**: Caleyron, F., Combescure, A., Faucher, V., & Potapov, S., "SPH modeling of fluid–solid interaction for dynamic failure analysis of fluid-filled thin shells", *Journal of Fluids and Structures*, 2012.
* **Gingold & Monaghan (1977)**: Gingold, R. A., & Monaghan, J. J., "Smoothed particle hydrodynamics: theory and application to non-spherical stars", *MNRAS*, 181(3), 375–389, 1977.
* **Kachanov (1986)**: Kachanov, L. M., *Introduction to Continuum Damage Mechanics*, Martinus Nijhoff, 1986.
* **Lemaitre & Chaboche (2004)**: Lemaitre, J., & Chaboche, J.-L., *Mechanics of Solid Materials*, Cambridge University Press, 2004.
* **Litvinov et al. (2015)**: Litvinov, S., Hu, X. Y., & Adams, N. A., "Towards consistence and convergence of conservative SPH approximations", *Journal of Computational Physics*, 301, 394–401, 2015.
* **Lucy (1977)**: Lucy, L. B., "A numerical approach to the testing of the fission hypothesis", *The Astronomical Journal*, 82, 1013–1024, 1977.
* **Oger et al. (2007)**: Oger, G., Doring, M., Alessandrini, B., & Ferrant, P., "An improved SPH method: Towards higher order convergence", *Journal of Computational Physics*, 225(2), 1472–1492, 2007.
* **Randles & Libersky (1996)**: Randles, P. W., & Libersky, L. D., "Smoothed Particle Hydrodynamics: Some recent improvements and applications", *Computer Methods in Applied Mechanics and Engineering*, 139, 375–408, 1996.
* **Simo & Hughes (2006)**: Simo, J. C., & Hughes, T. J. R., *Computational Inelasticity*, Springer, 2006.
* **Simo (2006)**: Simo, J. C., *Computational Mechanics / Hyperelasticity*, 2006.
* **Yue et al. (2015)**: Yue, Y., Smith, B., Batty, C., Zheng, C., & Grinspun, E., "Continuum foam: A material point method for shear-dependent flows", *ACM Transactions on Graphics*, 34(5), 2015.
* **Zhang et al. (2025)**: Zhang, C., et al., Updated-Lagrangian SPH solid-dynamics formulation in SPHinXsys, 2025.
