//! The inner loops in which Mirum's searches for cars and dragsters spend their time. Each does the arithmetic of the Python function that its comment names, and that function stays: it runs where this file can't, and the tests hold the two against each other.
//! Built for WebAssembly by `build.py` beside this file, so one small file serves every computer and gives every one of them the same numbers.
use std::f64::consts::PI;
use std::slice::{from_raw_parts as inp, from_raw_parts_mut as outp};

static mut ROOM: Vec<f64> = Vec::new();

/// Where the caller puts its arrays: so many numbers of 8 bytes.
/// # Safety
/// One thread, and nobody still reads what an earlier call gave.
#[no_mangle]
pub unsafe extern "C" fn room(count: usize) -> *mut f64 {
    let all = &mut *std::ptr::addr_of_mut!(ROOM);
    if all.len() < count { all.resize(count, 0.0); }
    all.as_mut_ptr()
}

/// ``x`` to the power ``p`` for an ``x`` above 0, right to some 13 digits; 0 for 0. The library's own is right to the last digit and takes eight times as long, which is most of a search.
#[inline(always)]
fn pow(x: f64, p: f64) -> f64 {
    const LN2: f64 = std::f64::consts::LN_2;
    if !(x >= f64::MIN_POSITIVE) { return if x == 0.0 && p < 0.0 { f64::INFINITY } else if x >= 0.0 { 0.0 } else { f64::NAN }; }
    let bits = x.to_bits();
    let mut e = ((bits >> 52) & 0x7ff) as f64 - 1023.0;
    let mut m = f64::from_bits((bits & 0x000f_ffff_ffff_ffff) | 0x3ff0_0000_0000_0000);
    if m > std::f64::consts::SQRT_2 { m *= 0.5; e += 1.0; }
    let s = (m - 1.0) / (m + 1.0);
    let q = s * s;
    let row = 1.0 + q * (1.0 / 3.0 + q * (1.0 / 5.0 + q * (1.0 / 7.0 + q * (1.0 / 9.0 + q * (1.0 / 11.0 + q * (1.0 / 13.0 + q * (1.0 / 15.0 + q * (1.0 / 17.0 + q / 19.0))))))));
    let y = p * (e * LN2 + 2.0 * s * row);
    if y > 700.0 { return f64::INFINITY; }
    if y < -700.0 { return 0.0; }
    let n = (y / LN2).round();
    let r = y - n * LN2;
    let up = 1.0 + r * (1.0 + r / 2.0 * (1.0 + r / 3.0 * (1.0 + r / 4.0 * (1.0 + r / 5.0 * (1.0 + r / 6.0 * (1.0 + r / 7.0 * (1.0 + r / 8.0 * (1.0 + r / 9.0 * (1.0 + r / 10.0 * (1.0 + r / 11.0 * (1.0 + r / 12.0)))))))))));
    up * f64::from_bits(((1023 + n as i64) as u64) << 52)
}

// ---------------------------------------------------------------- cars
const MELT: f64 = 9.0;
const INNER: f64 = 1.9;

#[derive(Clone, Copy, Default)]
struct Term { h: f64, high: f64, p: f64, w: f64 }

/// The sum's logarithm and its slope.
fn sum2(t: &[Term], m: f64) -> (f64, f64) {
    let (mut s, mut d) = (0.0, 0.0);
    for q in t {
        let b = pow((m / q.high).min(1e4), q.p);
        let r = q.h + b;
        let one = q.w * if r <= 0.0 { 1e27 } else { pow(r, -MELT / q.p).min(1e27) };
        s += one;
        if r > 0.0 && m > 0.0 { d -= MELT * one * b / (r * m); }
    }
    (s.ln(), d / s)
}

/// The height at which the melted forms have the size 1, between 0 and `far`; `guess` from the neighbours.
fn height(t: &[Term], far: f64, guess: f64) -> f64 {
    let (mut a, mut b) = (0.0, far);
    let mut m = if guess > 0.0 && guess < far { guess } else { 0.3 * far };
    for _ in 0..80 {
        let (v, d) = sum2(t, m);
        if v > 0.0 { a = m } else { b = m }
        if b - a < 1e-7 { break; }
        let next = if d < 0.0 && v.is_finite() { m - v / d } else { f64::NAN };
        let next = if next > a && next < b { next } else { 0.5 * (a + b) };
        if (next - m).abs() < 2e-7 { return next; }
        m = next;
    }
    0.5 * (a + b)
}

/// forms: n stations x k forms x 8 fields. z out: n x 2 x cols; y out: n x cols.
/// # Safety
/// Disjoint, contiguous buffers of the lengths told.
#[no_mangle]
pub unsafe extern "C" fn outline(n: usize, k: usize, cols: usize, forms: *const f64, share: *const f64, far: *const f64, y: *mut f64, z: *mut f64) {
    let (forms, share, far) = (inp(forms, n * k * 8), inp(share, cols), inp(far, 2));
    let (y, z) = (outp(y, n * cols), outp(z, n * 2 * cols));
    let mut last = 0.0;
    for i in 0..n {
        let rows = &forms[i * k * 8..(i + 1) * k * 8];
        let (half0, low) = (rows[1], rows[2]);
        // the widest line: how far out at the height of every form's own widest line
        let size = |m: f64| {
            let mut s = 0.0;
            for r in rows.chunks_exact(8) {
                if r[7] == 0.0 { continue; }
                let p = if m < r[0] { r[5].min(INNER) } else { r[5] };
                let a = pow(((m - r[0]).abs() / r[1]).min(1e4), p);
                s += r[7] * if a <= 0.0 { 1e27 } else { pow(a, -MELT / p).min(1e27) };
            }
            s.ln()
        };
        let (mut a, mut b) = (half0 * 0.9, half0 * 1.35 + 1e-6);
        let (mut fa, mut fb) = (size(a), size(b));
        if !(fa > 0.0) { b = a; } else if fb > 0.0 { a = b; } else {
            let g = last * half0;
            for m in [g - 0.004 * half0, g + 0.004 * half0] { if m > a && m < b { let v = size(m); if v > 0.0 { a = m; fa = v } else { b = m; fb = v } } }
            let mut side = 0;
            for _ in 0..60 {
                if b - a < 1e-8 { break; }
                let mut m = (a * fb - b * fa) / (fb - fa);
                if !(m > a && m < b) { m = 0.5 * (a + b); }
                let v = size(m);
                if v.abs() < 1e-9 { a = m; b = m; break; }
                if v > 0.0 { a = m; fa = v; if side == 1 { fb *= 0.5 } side = 1; } else { b = m; fb = v; if side == -1 { fa *= 0.5 } side = -1; }
            }
        }
        let half = 0.5 * (a + b);
        last = half / half0;
        for up in 0..2 {
            let (mut guess, mut before) = (0.0, 0.0);
            for j in 0..cols {
                let yy = half * share[j];
                if up == 0 { y[i * cols + j] = yy; }
                let out = &mut z[i * 2 * cols + up * cols + j];
                if j + 1 == cols { *out = low; continue; }
                let mut t = [Term::default(); 8];
                let mut used = 0;
                for r in rows.chunks_exact(8) {
                    if r[7] == 0.0 { continue; }
                    let p = if up == 0 { r[6] } else if yy < r[0] { r[5].min(INNER) } else { r[5] };
                    t[used] = Term { h: pow(((yy - r[0]).abs() / r[1]).min(1e4), p), high: if up == 1 { r[3] } else { r[4] }, p, w: r[7] };
                    used += 1;
                }
                let m = height(&t[..used], far[up], guess);
                guess = if j > 0 { (2.0 * m - before).max(0.5 * m) } else { m };
                before = m;
                *out = low + if up == 1 { m } else { -m };
            }
        }
    }
}

/// Points evenly spaced along every outline. y, z: n x m; out: n x count each.
/// # Safety
/// As above.
#[no_mangle]
pub unsafe extern "C" fn spaced(n: usize, m: usize, count: usize, y: *const f64, z: *const f64, oy: *mut f64, oz: *mut f64) {
    let (y, z, oy, oz) = (inp(y, n * m), inp(z, n * m), outp(oy, n * count), outp(oz, n * count));
    let mut along = vec![0.0; m];
    for i in 0..n {
        let (py, pz) = (&y[i * m..(i + 1) * m], &z[i * m..(i + 1) * m]);
        for j in 1..m { along[j] = along[j - 1] + ((py[j] - py[j - 1]) * (py[j] - py[j - 1]) + (pz[j] - pz[j - 1]) * (pz[j] - pz[j - 1])).sqrt(); }
        let total = along[m - 1];
        let mut j = 0;
        for c in 0..count {
            let want = total * c as f64 / (count - 1) as f64;
            while j + 2 < m && along[j + 1] < want { j += 1; }
            let d = along[j + 1] - along[j];
            let f = if d > 0.0 { ((want - along[j]) / d).clamp(0.0, 1.0) } else { 0.0 };
            oy[i * count + c] = py[j] + (py[j + 1] - py[j]) * f;
            oz[i * count + c] = pz[j] + (pz[j + 1] - pz[j]) * f;
        }
    }
}

/// A lap with motors: `_hybrid_lap.drive`. rows of 160: side, brake, back, able front, able rear, plain front, plain rear, strong front, strong rear.
/// # Safety
/// As above.
#[no_mangle]
pub unsafe extern "C" fn drive(n: usize, cut: f64, slip: f64, limit: *const f64, bend: *const f64, ds: *const f64, table: *const f64, v: *mut f64) {
    let (limit, bend, ds, t, v) = (inp(limit, n), inp(bend, n), inp(ds, n), inp(table, 9 * 160), outp(v, n));
    v.copy_from_slice(limit);
    let mut start = 0;
    for i in 0..n { if limit[i] < limit[start] { start = i; } }
    let at = |row: usize, i: usize, w: f64| t[row * 160 + i] + (t[row * 160 + i + 1] - t[row * 160 + i]) * w;
    let mut a = start;
    for step in 0..n {
        let b = (a + 1) % n;
        let x = v[a];
        let i = (x as usize).saturating_sub(1).min(158);
        let w = x - 1.0 - i as f64;
        let (ay, top) = (x * x * bend[a], at(0, i, w));
        let left = (1.0 - (ay / top.max(1e-6)).powi(2)).max(0.0).sqrt();
        let r = if x < cut { 7 } else { 5 };
        let ahead = at(r, i, w).min(at(3, i, w) * left) + at(r + 1, i, w).min(at(4, i, w) * left) - at(2, i, w) - ay * slip * 0.6;
        let new = (x * x + 2.0 * ahead * ds[a]).max(1.0).sqrt();
        if b != start || step == n - 1 { v[b] = new.min(limit[b]); }
        a = b;
    }
    v[start] = limit[start];
    let mut a = start;
    for _ in 0..n {
        let b = (a + n - 1) % n;
        let x = v[a];
        let i = (x as usize).saturating_sub(1).min(158);
        let w = x - 1.0 - i as f64;
        let (ay, top) = (x * x * bend[a], at(0, i, w));
        let left = (1.0 - (ay / top.max(1e-6)).powi(2)).max(0.0).sqrt();
        let slow = at(1, i, w) * left + at(2, i, w) * (1.0 - left);
        v[b] = v[b].min((x * x + 2.0 * slow * ds[b]).sqrt());
        a = b;
    }
}

/// From standing to 400 km/h, as `road.sprint` without rocket, trace or run-up. rows of 220: with, without, gear, back, draw, between.
/// out: seconds to 400 km/h or -1, last speed, J left, J of heat.
/// # Safety
/// As above.
#[no_mangle]
pub unsafe extern "C" fn sprint(hybrid: i32, shift: f64, lag: f64, battery: f64, warms: f64, speeds: *const f64, table: *const f64, out: *mut f64) {
    let (s, t, out) = (inp(speeds, 220), inp(table, 6 * 220), outp(out, 4));
    let draw = hybrid != 0;
    let step = 0.004;
    let (mut v, mut time, mut wait, mut now, mut full, mut left, mut warm) = (0.0f64, 0.0f64, 0.0f64, 0i64, 0.35f64, battery, 0.0f64);
    let mut clock: Option<f64> = None;
    let mut there = -1.0;
    while time < 90.0 && v * 3.6 < 400.001 {
        let i = (if v < 40.0 { ((v - 0.5) * 2.0) as i64 } else { 79 + (v - 40.0) as i64 }).clamp(0, 218) as usize;
        let w = ((v - s[i]) / (s[i + 1] - s[i])).clamp(0.0, 1.0);
        let at = |r: usize| t[r * 220 + i] + (t[r * 220 + i + 1] - t[r * 220 + i]) * w;
        let mut a = at(if left > 0.0 { 0 } else { 1 });
        let g = at(2) as i64;
        if g > now { now = g; wait = shift; }
        if lag != 0.0 && full < 1.0 {
            full = (full + step / lag * (1.1 - full) * 2.0).min(1.0);
            if v > 15.0 { a = a.min((a + at(3)) * full.max(0.35)); }
        }
        let coasting = wait > 0.0;
        if coasting { wait -= step; a = -at(3) + if draw && left > 0.0 { at(5) } else { 0.0 }; }
        if left > 0.0 && draw { let q = at(4); left = (left - q * step).min(battery); warm += warms * q * q * step; }
        let v2 = (v + a * step).max(0.0);
        time += step;
        if clock.is_none() { clock = Some(time); }
        if v * 3.6 < 400.0 && 400.0 <= v2 * 3.6 { there = time - clock.unwrap_or(0.0); }
        v = v2;
        if a < 0.004 && !coasting && v > 20.0 { break; }
    }
    out[0] = there; out[1] = v; out[2] = left; out[3] = warm;
}

fn slopes(x: &[f64], y: &[f64], bc: (i32, i32)) -> Vec<f64> {
    // first derivatives at the knots of the twice differentiable cubic; bc 1: slope 0 there, 2: no bend there
    let n = x.len();
    let h: Vec<f64> = (1..n).map(|i| x[i] - x[i - 1]).collect();
    let d: Vec<f64> = (1..n).map(|i| (y[i] - y[i - 1]) / h[i - 1]).collect();
    let (mut lo, mut di, mut up, mut r) = (vec![0.0; n], vec![0.0; n], vec![0.0; n], vec![0.0; n]);
    if bc.0 == 1 { di[0] = 1.0; } else { di[0] = 2.0; up[0] = 1.0; r[0] = 3.0 * d[0]; }
    for i in 1..n - 1 { lo[i] = h[i]; di[i] = 2.0 * (h[i - 1] + h[i]); up[i] = h[i - 1]; r[i] = 3.0 * (h[i] * d[i - 1] + h[i - 1] * d[i]); }
    if bc.1 == 1 { di[n - 1] = 1.0; } else { di[n - 1] = 2.0; lo[n - 1] = 1.0; r[n - 1] = 3.0 * d[n - 2]; }
    for i in 1..n { let f = lo[i] / di[i - 1]; di[i] -= f * up[i - 1]; r[i] -= f * r[i - 1]; }
    let mut m = vec![0.0; n];
    m[n - 1] = r[n - 1] / di[n - 1];
    for i in (0..n - 1).rev() { m[i] = (r[i] - up[i] * m[i + 1]) / di[i]; }
    m
}

fn herm(h: f64, y0: f64, y1: f64, m0: f64, m1: f64, t: f64) -> f64 {
    let d = (y1 - y0) / h;
    let c = (m0 + m1 - 2.0 * d) / h;
    let u = t * h;
    ((c / h * u + (d - m0) / h - c) * u + m0) * u + y0
}

fn pchip_mid(x: &[f64], y: &[f64], want: &[usize]) -> Vec<f64> {
    let n = x.len();
    let h: Vec<f64> = (1..n).map(|i| x[i] - x[i - 1]).collect();
    let d: Vec<f64> = (1..n).map(|i| (y[i] - y[i - 1]) / h[i - 1]).collect();
    let mut m = vec![0.0; n];
    if n == 2 { m[0] = d[0]; m[1] = d[0]; } else {
        for i in 1..n - 1 {
            if d[i - 1] * d[i] > 0.0 { let (w1, w2) = (2.0 * h[i] + h[i - 1], h[i] + 2.0 * h[i - 1]); m[i] = (w1 + w2) / (w1 / d[i - 1] + w2 / d[i]); }
        }
        let end = |h0: f64, h1: f64, d0: f64, d1: f64| {
            let e = ((2.0 * h0 + h1) * d0 - h0 * d1) / (h0 + h1);
            if e * d0 <= 0.0 { 0.0 } else if d0 * d1 <= 0.0 && e.abs() > 3.0 * d0.abs() { 3.0 * d0 } else { e }
        };
        m[0] = end(h[0], h[1], d[0], d[1]);
        m[n - 1] = end(h[n - 2], h[n - 3], d[n - 2], d[n - 3]);
    }
    want.iter().map(|&i| herm(h[i], y[i], y[i + 1], m[i], m[i + 1], 0.5)).collect()
}

/// `smooth.law._curve`: knots, values and slopes. Returns how many knots, or minus one where the strict curve has to take over.
/// # Safety
/// As above; knots, held and slope have room for 512.
#[no_mangle]
pub unsafe extern "C" fn curve(n: usize, s: *const f64, y: *const f64, b0: i32, b1: i32, knots: *mut f64, held: *mut f64, slope: *mut f64) -> i32 {
    let (s, y) = (inp(s, n), inp(y, n));
    let (lo, hi) = y.iter().fold((f64::MAX, f64::MIN), |q, &v| (q.0.min(v), q.1.max(v)));
    let spread = hi - lo;
    let (mut x, mut v) = (s.to_vec(), y.to_vec());
    let (mut kx, mut kv, mut km) = (x.clone(), v.clone(), vec![0.0; n]);
    if spread > 0.0 {
        for _ in 0..4 {
            km = slopes(&x, &v, (b0, b1));
            kx = x.clone(); kv = v.clone();
            let mut past = vec![];
            for i in 0..x.len() - 1 {
                let (mut a, mut b) = (f64::MIN, f64::MAX);
                for k in 0..21 { let q = herm(x[i + 1] - x[i], v[i], v[i + 1], km[i], km[i + 1], k as f64 / 20.0); a = a.max(q); b = b.min(q); }
                if a > v[i].max(v[i + 1]) + 0.01 * spread || b < v[i].min(v[i + 1]) - 0.01 * spread { past.push(i); }
            }
            if past.is_empty() { break; }
            let more = pchip_mid(&x, &v, &past);
            let (mut nx, mut nv, mut c) = (vec![], vec![], 0);
            for i in 0..x.len() {
                nx.push(x[i]); nv.push(v[i]);
                if c < past.len() && past[c] == i { nx.push((x[i] + x[i + 1]) / 2.0); nv.push(more[c]); c += 1; }
            }
            x = nx; v = nv;
        }
        // how far it passes the values that were asked for
        let mut j = 0;
        for i in 0..n - 1 {
            let (mut a, mut b) = (f64::MIN, f64::MAX);
            for k in 0..41 {
                let q = s[i] + (s[i + 1] - s[i]) * k as f64 / 40.0;
                while j + 2 < kx.len() && kx[j + 1] <= q { j += 1; }
                while j > 0 && kx[j] > q { j -= 1; }
                let h = kx[j + 1] - kx[j];
                let e = herm(h, kv[j], kv[j + 1], km[j], km[j + 1], (q - kx[j]) / h);
                a = a.max(e); b = b.min(e);
            }
            if a - y[i].max(y[i + 1]) > 0.045 * spread || y[i].min(y[i + 1]) - b > 0.045 * spread { return -1; }
        }
    }
    let k = kx.len();
    outp(knots, k).copy_from_slice(&kx); outp(held, k).copy_from_slice(&kv); outp(slope, k).copy_from_slice(&km);
    k as i32
}

/// What `road.loads` and `road.grip` need. Order as in `Axles::of`.
struct Axles { mass: f64, front: f64, height: f64, base: f64, down_f: f64, down_r: f64, keeps: f64, fan: f64, fan_f: f64, area_f: f64, area_r: f64, grip: f64, usual: f64, fades: f64, tires: f64,
    held: f64, drive: i32, split: f64, drag: f64, passes: f64, track: f64, roll: f64, tuck: f64, brake: f64 }
const G: f64 = 9.81;
impl Axles {
    fn of(p: &[f64]) -> Self { Axles { mass: p[0], front: p[1], height: p[2], base: p[3], down_f: p[4], down_r: p[5], keeps: p[6], fan: p[7], fan_f: p[8], area_f: p[9], area_r: p[10], grip: p[11], usual: p[12], fades: p[13], tires: p[14],
        held: p[15], drive: p[16] as i32, split: p[17], drag: p[18], passes: p[19], track: p[20], roll: p[21], tuck: p[22], brake: p[23] } }
    fn loads(&self, v: f64, ax: f64) -> (f64, f64) {
        let q = 0.6 * v * v * self.keeps;
        let shift = self.mass * ax * self.height / self.base;
        ((self.mass * G * self.front + q * self.down_f + self.fan * self.fan_f - shift).max(0.0), (self.mass * G * (1.0 - self.front) + q * self.down_r + self.fan * (1.0 - self.fan_f) + shift).max(0.0))
    }
    fn mu(&self, load: f64, area: f64, v: f64) -> f64 { self.grip * pow((load.max(50.0) / area / self.usual).clamp(0.15, 12.0), -self.fades) * (1.0 - self.tires * v) }
    fn holds(&self, v: f64, ax: f64) -> (f64, f64) { let (f, r) = self.loads(v, ax); (f * self.mu(f / 2.0, self.area_f, v), r * self.mu(r / 2.0, self.area_r, v)) }
    fn rolls(v: f64) -> f64 { 0.0110 + 0.4e-7 * (v * 3.6) * (v * 3.6) }
    fn resists(&self, v: f64) -> f64 { let (f, r) = self.loads(v, 0.0); 0.6 * v * v * self.drag + Self::rolls(v) * (f + r) }
}

/// `road.shares`: rows out: rear, front, draw, motor, mate, engine. more: out, battery_in, motors, torque over radius, end, mate, good, gears.
/// # Safety
/// As above.
#[no_mangle]
pub unsafe extern "C" fn shares(n: usize, p: *const f64, more: *const f64, v: *const f64, watts: *const f64, made: *const f64, out: *mut f64) {
    let a = Axles::of(inp(p, 24));
    let (q, v, watts, made, out) = (inp(more, 8), inp(v, n), inp(watts, n), inp(made, n), outp(out, 6 * n));
    let (most, takes, motors, torque, end, mate, good, gears) = (q[0], q[1], q[2], q[3], q[4], q[5], q[6], q[7]);
    for i in 0..n {
        let (x, w, m) = (v[i].max(0.5), watts[i], made[i]);
        let able = if x <= end { motors.min(torque * x / gears) } else { 0.0 };
        let back = a.resists(x);
        let mut ax = 0.0;
        let mut r = [0.0; 6];
        for _ in 0..14 {
            let (mut f, mut h) = a.holds(x, ax);
            f *= a.held; h *= a.held;
            if a.drive == 2 { h += f.min(h * a.split / (1.0 - a.split)); }
            let rests = h * x / a.passes - w;
            let spare = (-rests).max(0.0).min(mate) * good;
            let mover = able.min(f * x / gears).min((most + m + spare) * good);
            let helps = mate.min(rests.max(0.0)).min((most + m - mover / good).max(0.0) * good);
            let (pr, pf) = (((w + helps) * a.passes / x).min(h), mover * gears / x);
            let new = 0.5 * ax + 0.5 * (pr + pf - back) / a.mass;
            r = [pr, pf, (mover / good + helps / good - m - spare).max(-takes), mover, helps + spare / good, w.min(h * x / a.passes + spare / good)];
            if new == ax { break; }
            ax = new;
        }
        for k in 0..6 { out[k * n + i] = r[k]; }
    }
}

/// `road.pushes`, and both holds without acceleration. drive: 0 rear, 1 front, 2 all.
/// # Safety
/// As above.
#[no_mangle]
pub unsafe extern "C" fn pushes(n: usize, p: *const f64, v: *const f64, watts: *const f64, out: *mut f64) {
    let a = Axles::of(inp(p, 24));
    let (v, watts, out) = (inp(v, n), inp(watts, n), outp(out, n));
    for i in 0..n {
        let x = v[i].max(0.5);
        let (wants, back) = (watts[i] * a.passes / x, a.resists(x));
        let (mut ax, mut push) = (0.0, 0.0);
        for _ in 0..12 {
            let (f, r) = a.holds(x, ax);
            let (f, r) = (f * a.held, r * a.held);
            push = wants.min(match a.drive { 2 => r + f.min(r * a.split / (1.0 - a.split)), 0 => r, _ => f });
            let new = 0.5 * ax + 0.5 * (push - back) / a.mass;
            if new == ax { break; }
            ax = new;
        }
        out[i] = push;
    }
}

/// rows out: `road.corners` and `road.brakes` at every v.
/// # Safety
/// As above.
#[no_mangle]
pub unsafe extern "C" fn limits(n: usize, p: *const f64, v: *const f64, bends: i32, out: *mut f64) {
    let a = Axles::of(inp(p, 24));
    let (v, out) = (inp(v, n), outp(out, n));
    for i in 0..n {
        let x = v[i];
        if bends != 0 {
            let (f, r) = a.loads(x, 0.0);
            let mut ay = 12.0f64;
            for _ in 0..25 {
                let lean = a.mass * ay * a.height / a.track;
                let one = |load: f64, area: f64, part: f64| { let m = (lean * part).min(load / 2.0); (load / 2.0 + m) * a.mu(load / 2.0 + m, area, x) + (load / 2.0 - m) * a.mu(load / 2.0 - m, area, x) };
                let new = 0.4 * ay + 0.6 * a.tuck * (one(f, a.area_f, a.roll) / a.front).min(one(r, a.area_r, 1.0 - a.roll) / (1.0 - a.front)) / a.mass;
                if new == ay { break; }
                ay = new;
            }
            out[i] = ay;
        } else {
            let air = 0.6 * x * x * (a.drag + a.brake);
            let mut ax = -10.0f64;
            for _ in 0..12 {
                let (f, r) = a.holds(x, ax);
                ax = 0.5 * ax - 0.5 * (0.94 * (f + r) + air + Axles::rolls(x) * a.mass * G) / a.mass;
            }
            out[i] = -ax;
        }
    }
}

// ---------------------------------------------------------------- dragsters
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
