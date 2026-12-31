//! Fixed-grid scoring only. The Python road model supplies all force curves.
//! One call per chunk; no threads here (the search already owns a process pool).
const S: usize = 220;
const L: usize = 160;
const PARAMS: usize = 6;
const FIXED: usize = PARAMS + 5 * S + 6 * L;

// Time to 400 km/h or the negative terminal speed on a miss. This is the
// search mode only: zero rollout, 4 ms steps and no trace allocation.
fn sprint(params: &[f64], curves: &[f64]) -> f64 {
    let (mass, shift, lag, motors, mut left) =
        (params[0], params[1], params[2], params[3], params[4]);
    let grid = &curves[..S];
    let (mut v, mut t, mut wait, mut gear, mut full) = (0.0_f64, 0.0, 0.0, 0, 0.35_f64);
    let dt = 0.004;
    let mut crossing = None;
    while t < 90.0 && v * 3.6 < 400.001 {
        let i = grid
            .partition_point(|&x| x <= v)
            .saturating_sub(1)
            .min(S - 2);
        let f = ((v - grid[i]) / (grid[i + 1] - grid[i])).clamp(0.0, 1.0);
        let at = |row: usize| {
            let k = row * S + i;
            curves[k] + f * (curves[k + 1] - curves[k])
        };
        let mut a = at(if left > 0.0 { 1 } else { 2 });
        let next = at(3) as usize;
        if next > gear {
            gear = next;
            wait = shift;
        }
        if lag != 0.0 && full < 1.0 {
            full = (full + dt / lag * (1.1 - full) * 2.0).min(1.0);
            if v > 15.0 {
                a = a.min((a + at(4) / mass) * full.max(0.35));
            }
        }
        let coasting = wait > 0.0;
        if coasting {
            wait -= dt;
            a = -at(4) / mass;
        }
        if left > 0.0 && motors != 0.0 {
            left -= motors.min(1e9) * dt;
        }
        let new = (v + a * dt).max(0.0);
        t += dt;
        if v * 3.6 < 400.0 && new * 3.6 >= 400.0 {
            crossing = Some(t - dt);
        }
        v = new;
        if a < 0.004 && !coasting && v > 20.0 {
            break;
        }
    }
    crossing.unwrap_or(-v)
}

fn lap(params: &[f64], curves: &[f64], limit: &[f64], track: &[f64], v: &mut [f64]) {
    let (motors, mut battery, slip) = (params[3], params[4], params[5]);
    let n = v.len();
    let (bend, ds) = track.split_at(n);
    let start = (0..n)
        .min_by(|&i, &j| limit[i].total_cmp(&limit[j]))
        .unwrap();
    v.copy_from_slice(limit);
    for braking in [false, true] {
        let mut a = start;
        for _ in 0..n {
            let b = if braking {
                (a + n - 1) % n
            } else {
                (a + 1) % n
            };
            let x = v[a];
            let i = (x as usize).saturating_sub(1).min(L - 2);
            let f = x - (i + 1) as f64;
            let at = |row: usize| {
                let k = row * L + i;
                curves[k] + (curves[k + 1] - curves[k]) * f
            };
            let ay = x * x * bend[a];
            let fraction = ay / at(0).max(1e-6);
            let left = (1.0 - fraction * fraction).max(0.0).sqrt();
            if braking {
                let slow = at(1) * left + at(3) * (1.0 - left);
                v[b] = v[b].min((x * x + 2.0 * slow * ds[b]).sqrt());
            } else {
                let motor = motors != 0.0 && battery > 0.0;
                let push = at(if motor || motors == 0.0 { 2 } else { 5 });
                let ahead = push.min(at(4) * left) - at(3) - ay * slip * 0.6;
                if motor && ahead > 0.0 {
                    battery -= motors * ds[a] / x.max(1.0);
                }
                v[b] = limit[b].min((x * x + 2.0 * ahead * ds[a]).max(1.0).sqrt());
            }
            a = b;
        }
        if !braking {
            v[start] = limit[start];
        }
    }
}

/// # Safety
/// Caller supplies disjoint, aligned, contiguous f64 buffers of the stated
/// lengths for this call only. The first two rows of input are |bend| and ds.
#[no_mangle]
pub unsafe extern "C" fn mirum_road_v1(
    n: usize,
    count: usize,
    input: *const f64,
    len: usize,
    output: *mut f64,
    out_len: usize,
) -> i32 {
    if !(2..=100000).contains(&n)
        || !(1..=64).contains(&count)
        || input.is_null()
        || output.is_null()
        || len != 2 * n + count * (FIXED + n)
        || out_len != count * (n + 1)
    {
        return 1;
    }
    let data = unsafe { std::slice::from_raw_parts(input, len) };
    let out = unsafe { std::slice::from_raw_parts_mut(output, out_len) };
    let (track, rows) = data.split_at(2 * n);
    if !data.iter().all(|x| x.is_finite()) {
        return 2;
    }
    for (row, result) in rows
        .chunks_exact(FIXED + n)
        .zip(out.chunks_exact_mut(n + 1))
    {
        let (params, body) = row.split_at(PARAMS);
        let (s, rest) = body.split_at(5 * S);
        let (l, limit) = rest.split_at(6 * L);
        if params[0] <= 0.0 || !s[..S].windows(2).all(|w| w[0] < w[1]) {
            return 3;
        }
        result[0] = sprint(params, s);
        lap(params, l, limit, track, &mut result[1..]);
    }
    if out.iter().all(|x| x.is_finite()) {
        0
    } else {
        4
    }
}

// One vertical ray, one side of the waist. The horizontal power and the
// exponent do not change during the eighteen bisections. Omit absent forms.
#[derive(Clone, Copy, Default)]
struct Term {
    horizontal: f64,
    height: f64,
    power: f64,
    weight: f64,
}
fn boundary(forms: &[f64], y: f64, upper: bool, far: f64, inner: f64, melt: f64) -> f64 {
    let mut terms = [Term::default(); 4];
    let mut used = 0;
    for row in forms.chunks_exact(8) {
        if row[7] == 0.0 {
            continue;
        }
        let power = if !upper {
            row[6]
        } else if y < row[0] {
            row[5].min(inner)
        } else {
            row[5]
        };
        terms[used] = Term {
            horizontal: ((y - row[0]).abs() / row[1]).min(1e4).powf(power),
            height: if upper { row[3] } else { row[4] },
            power,
            weight: row[7],
        };
        used += 1;
    }
    let low = forms[2];
    let sign = if upper { 1.0 } else { -1.0 };
    let (mut a, mut b) = (0.0, far);
    for _ in 0..18 {
        let m = (a + b) / 2.0;
        let dz = ((low + sign * m) - low).abs();
        let mut whole = 0.0;
        for term in &terms[..used] {
            let sum = term.horizontal + (dz / term.height).min(1e4).powf(term.power);
            // size^-melt = (a^p+b^p)^(-melt/p), with the same size floor.
            whole += term.weight * sum.powf(-melt / term.power).min(1e-3_f64.powf(-melt));
        }
        if whole > 1.0 {
            a = m;
        } else {
            b = m;
        }
    }
    low + sign * (a + b) / 2.0
}

/// # Safety
/// Non-overlapping contiguous f64 buffers with the given lengths. Input:
/// lower/upper bounds, inner exponent, melt, then four 8-field forms and
/// the y samples per station. Output: lower and upper z per station.
#[no_mangle]
pub unsafe extern "C" fn mirum_outline_v1(
    n: usize,
    cols: usize,
    input: *const f64,
    len: usize,
    output: *mut f64,
    out_len: usize,
) -> i32 {
    if !(1..=100000).contains(&n)
        || !(2..=2048).contains(&cols)
        || input.is_null()
        || output.is_null()
        || len != 4 + n * (32 + cols)
        || out_len != n * 2 * cols
    {
        return 1;
    }
    let data = unsafe { std::slice::from_raw_parts(input, len) };
    if !data.iter().all(|x| x.is_finite()) {
        return 2;
    }
    let out = unsafe { std::slice::from_raw_parts_mut(output, out_len) };
    for (row, z) in data[4..]
        .chunks_exact(32 + cols)
        .zip(out.chunks_exact_mut(2 * cols))
    {
        let (forms, ys) = row.split_at(32);
        for side in 0..2 {
            for (j, &y) in ys.iter().enumerate() {
                z[side * cols + j] = if j + 1 == cols {
                    forms[2]
                } else {
                    boundary(forms, y, side == 1, data[side], data[2], data[3])
                };
            }
        }
    }
    if out.iter().all(|x| x.is_finite()) {
        0
    } else {
        4
    }
}
