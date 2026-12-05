# Feil & Nendel, "Optimal Market Making in Prediction Markets", arXiv:2607.17991v1 (20 Jul 2026)
- Price p_t = f(L_t), martingale (logistic f => dp = p(1-p) sigma dW). Belief = market price ("assuming market efficiency").
- Single contract with shorting; inventory q = net YES (YES+NO pair nets to 0) -> our residual = q_UP - q_DOWN.
- Fills: independent Poisson measures M^b, M^a, independent of W (sec 2.1.3). => NO adverse selection / informed flow by construction.
- Objective (sec 2.2): E[X_T + q_T Y + Phi(p_T,q_T) - gamma * int q_s^2 vs(s,p_s)^2 ds], Phi(SV) = -gamma_T q^2 p(1-p).
- HJB reduced to V(t,p,q) (eq HJB, TC); quotes from Prop 3.2: pi* = (Lambda)^-1(-dH/dz / Delta), z = (V(q)-V(q±Delta))/Delta.
- Numerics (sec 4, Table 1): illustrative params, "not calibrated to a specific contract"; intensities A(t,p)B(t,p,pi), k0=35,k1=50; gamma=4e-3, gammaT=1e-3, Delta=10, Q=100.
- Findings: spread narrows over time except near settlement at p~0.5 (widens); skew decreasing in inventory; inventory risk vanishes as p->0/1 (p(1-p)).
- Table 2 (10,000 MC paths, simulated): Baseline myopic PnL 12.47 sd 28.11 |qT| 49.37 VaR5 32.41 ES5 40.50; Optimal 12.39 sd 10.34 |qT| 15.23 VaR5 4.20 ES5 9.68.
- => risk reduction at ~same mean (-0.6%); NO empirical data; NO adverse selection; NO fees/ticks/queue.
