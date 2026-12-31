//! The three loops that take most of a dragster's quick score, compiled: the pull of the panels on each other, the layer at the skin, and the race. The arithmetic is that of `smooth/panels.py` and `dragsters/race/run.py`.
use std::f64::consts::PI;
use std::slice::{from_raw_parts as inp, from_raw_parts_mut as outp};

/// `panels._pull` added up over the body and its three mirror images. at: m x 3, corners: n x 4 x 3, area: n, out: 3 x m x n.
/// # Safety
/// Pointers to arrays of the sizes given.
#[no_mangle]
pub unsafe extern "C" fn pull(m: usize, n: usize, at: *const f64, corners: *const f64, area: *const f64, out: *mut f64) {
    let (at, c, area, out) = (inp(at, 3 * m), inp(corners, 12 * n), inp(area, n), outp(out, 3 * m * n));
    out.fill(0.0);
    let g = 0.5 / 3f64.sqrt();
    let mut p = vec![[vec![0.0; n], vec![0.0; n], vec![0.0; n]]; 4];
    let share: Vec<f64> = area.iter().map(|a| a / (16.0 * PI)).collect();
    let (ox, rest) = out.split_at_mut(m * n);
    let (oy, oz) = rest.split_at_mut(m * n);
    let mut q = 0;
    for u in [0.5 - g, 0.5 + g] { for v in [0.5 - g, 0.5 + g] {
        for i in 0..n { for k in 0..3 { p[q][k][i] = (1.0 - u) * (1.0 - v) * c[12 * i + k] + u * (1.0 - v) * c[12 * i + 3 + k] + u * v * c[12 * i + 6 + k] + (1.0 - u) * v * c[12 * i + 9 + k]; } }
        q += 1;
    } }
    for flip in [[1.0, 1.0, 1.0], [1.0, -1.0, 1.0], [1.0, 1.0, -1.0], [1.0, -1.0, -1.0]] {
        for w in &p {
            for j in 0..m {
                let (x, y, z) = (at[3 * j], at[3 * j + 1], at[3 * j + 2]);
                let (rx, ry, rz) = (&mut ox[j * n..(j + 1) * n], &mut oy[j * n..(j + 1) * n], &mut oz[j * n..(j + 1) * n]);
                let (px, py, pz, s) = (&w[0][..n], &w[1][..n], &w[2][..n], &share[..n]);
                for i in 0..n {
                    let (a, b, d) = (x - px[i] * flip[0], y - py[i] * flip[1], z - pz[i] * flip[2]);
                    let far = (a * a + b * b + d * d).max(1e-18);
                    let e = s[i] / (far * far.sqrt());
                    rx[i] += a * e; ry[i] += b * e; rz[i] += d * e;
                }
            }
        }
    }
}

fn h_of(h1: f64) -> f64 {
    let h = h1.max(3.32);
    if h >= 5.3 { 1.1 + 0.86 * (h - 3.3).powf(-0.777) } else { 0.6778 + 1.1536 * (h - 3.3).powf(-0.326) }
}

fn h1_of(h: f64) -> f64 {
    if h <= 1.6 { 3.3 + 0.8234 * (h - 1.1).max(1e-3).powf(-1.287) } else { 3.3 + 1.5501 * (h - 0.6778).max(1e-3).powf(-3.064) }
}

/// The turbulent march of `panels.layer`, strip by strip; what is laminar has been worked out before. All arrays steps x strips. thin, h_lam, rub_lam: laminar values. theta, shape, rub come in laminar and go out whole.
/// # Safety
/// As above.
#[no_mangle]
pub unsafe extern "C" fn march(steps: usize, strips: usize, nu: f64, separates: f64, ds: *const f64, u: *const f64, width: *const f64, thin: *const f64, turned: *const i64, theta: *mut f64, shape: *mut f64, rub: *mut f64, gone: *mut i64) {
    let a = steps * strips;
    let (ds, u, width, thin, turned) = (inp(ds, a - strips), inp(u, a), inp(width, a), inp(thin, a), inp(turned, strips));
    let (theta, shape, rub, gone) = (outp(theta, a), outp(shape, a), outp(rub, a), outp(gone, strips));
    for s in 0..strips {
        gone[s] = steps as i64;
        let from = turned[s] as usize;
        if from >= steps { continue; }
        let (mut t, mut h1) = (thin[from.max(1) * strips + s], h1_of(1.45));
        for k in from.max(1)..steps {
            let i = k * strips + s;
            if k != from && gone[s] == steps as i64 {
                let (b, step) = (i - strips, ds[(k - 1) * strips + s]);
                let h = step / 4.0;
                let (du, dw) = ((u[i] - u[b]) / step.max(1e-9), (width[i] - width[b]) / step.max(1e-9));
                for j in 0..4 {
                    let f = (j as f64 + 0.5) / 4.0;
                    let (ue, w) = (u[b] + (u[i] - u[b]) * f, width[b] + (width[i] - width[b]) * f);
                    let hh = h_of(h1);
                    let rt = (ue * t / nu).max(50.0);
                    let cf = 0.246 * 10f64.powf(-0.678 * hh) * rt.powf(-0.268);
                    let pull_in = 0.0306 * (h1 - 3.0).max(1e-3).powf(-0.6169);
                    let dt = cf / 2.0 - (hh + 2.0) * t / ue * du - t / w.max(1e-9) * dw;
                    let dm = pull_in - t * h1 * (du / ue + dw / w.max(1e-9));
                    let new = (t + h * dt).max(1e-7);
                    h1 = ((t * h1 + h * dm) / new).clamp(3.32, 14.0);
                    t = new;
                }
            }
            let hh = h_of(h1);
            if hh > separates && gone[s] == steps as i64 { gone[s] = k as i64; }
            let rt = (u[i] * t / nu).max(50.0);
            theta[i] = t;
            shape[i] = hh;
            rub[i] = if k as i64 >= gone[s] { 0.0 } else { (0.246 * 10f64.powf(-0.678 * hh) * rt.powf(-0.268)).max(0.0) };
        }
    }
}

/// `run.race` for one car. p: mass, rolling mass, drag area, lift area, pitch volume, friction share, rolling, bearing, axle over wheel, line, wheelbase, front axle, balance x and z, cartridge x, push z, peak, decay, lasts, gas, shell, air, track, step, longest.
/// # Safety
/// As above.
#[no_mangle]
pub unsafe extern "C" fn race(p: *const f64, out: *mut f64) {
    let (p, out) = (inp(p, 25), outp(out, 5));
    let g = 9.81;
    let (gas_g, shell_g) = (p[19], p[20]);
    let (mass, rolling, gas0) = (p[0] / 1e3 + shell_g / 1e3, p[1] / 1e3, gas_g / 1e3);
    let impulse = p[16] * p[17] * (1.0 - (-p[18] / p[17]).exp());
    let half = p[21] / 2.0 * 1e-6;
    let (track, step, base) = (p[22], p[23], p[10] / 1e3);
    let (mut x, mut v, mut t, mut burned) = (0.0f64, 0.0f64, 0.0f64, 0.0f64);
    let (mut finish, mut top_v, mut top_a, mut lf, mut lr) = (f64::NAN, 0.0f64, 0.0f64, f64::INFINITY, f64::INFINITY);
    while t < p[24] {
        let push = if t + step / 2.0 <= p[18] { p[16] * (-(t + step / 2.0) / p[17]).exp() } else { 0.0 };
        let gas = gas0 * (1.0 - burned / impulse).clamp(0.0, 1.0);
        let total = mass + gas;
        let q = half * v * v;
        let slower = (v / 20.0).max(0.05).powf(-0.35);
        let drag = q * p[2] * (1.0 - p[5] + p[5] * slower);
        let lift = q * p[3];
        let carried = (total * g - lift).max(0.0);
        let held = drag + (p[6] + p[7] * p[8]) * carried + if v > 0.0 { p[9] } else { 0.0 };
        let a = (push - held).max(if v > 0.0 { f64::NEG_INFINITY } else { 0.0 }) / (total + rolling);
        let cart = shell_g / 1e3 + gas;
        let xc = (p[0] / 1e3 * p[12] + cart * p[14]) / (p[0] / 1e3 + cart);
        let zc = (p[0] / 1e3 * p[13] + cart * p[15]) / (p[0] / 1e3 + cart);
        let rear = (total * g * (xc - p[11]) / 1e3 - push * p[15] / 1e3 + total * a * zc / 1e3 + q * p[4] / 1e3) / base;
        let front = total * g - lift - rear;
        lf = lf.min(front);
        lr = lr.min(rear);
        let v_new = (v + a * step).max(0.0);
        let x_new = x + (v + v_new) / 2.0 * step;
        let there = x_new >= track;
        if there { finish = t + step * (track - x) / (x_new - x).max(1e-12); }
        burned += push * step;
        x = x_new; v = v_new; t += step;
        top_v = top_v.max(v);
        top_a = top_a.max(a);
        if there { break; }
    }
    out.copy_from_slice(&[finish, top_v, top_a, lf, lr]);
}
