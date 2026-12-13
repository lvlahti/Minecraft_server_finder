#![no_std]

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    unsafe { core::arch::asm!("ud2", options(noreturn)) }
}

#[unsafe(no_mangle)]
pub extern "C" fn finder_abi() -> u32 { 1 }

/// # Safety
/// Caller supplies disjoint buffers of the stated byte lengths, valid throughout this call.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn surface_rgba(src: *const u8, size: usize, dst: *mut u8, capacity: usize) -> bool {
    if src.is_null() || dst.is_null() || size == 0 || size > 384*256*3 || size%3 != 0 || capacity != size/3*4 {
        return false;
    }
    let rgb = unsafe { core::slice::from_raw_parts(src, size) };
    let rgba = unsafe { core::slice::from_raw_parts_mut(dst, capacity) };
    for (p,out) in rgb.chunks_exact(3).zip(rgba.chunks_exact_mut(4)) {
        out[0]=p[0]; out[1]=p[1]; out[2]=p[2];
        out[3]=if p[0]==36 && p[1]==43 && p[2]==49 {0} else {255};
    }
    true
}

const LIMIT: i32 = 29_999_984;

#[repr(C)]
#[derive(Clone,Copy)]
pub struct Tile { x:i32, z:i32, step:i32 }

/// # Safety
/// Output must point to capacity writable, aligned Tile records.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn visible(cx:f64,cz:f64,scale:f64,width:i32,height:i32,
    requested:i32,margin:i32,output:*mut Tile,capacity:usize)->i32 {
    if output.is_null() || capacity>4096 || width<1 || height<1 || width>65536 || height>65536 ||
        !(0.03125..=16.0).contains(&scale) || !(0..=4).contains(&margin) ||
        !cx.is_finite() || !cz.is_finite() || cx.abs()>30_000_000.0 || cz.abs()>30_000_000.0 {return -1;}
    let mut step=requested;
    if step==0 {
        step=1;
        while step<128 && (width as f64>480.0*scale*step as f64 || height as f64>345.6*scale*step as f64) {
            step*=2;
        }
    }
    if step>128 {return 0;}
    if step<1 || step.count_ones()!=1 {return -1;}
    let span=step*192;
    let range=|c:f64,len:i32|{
        let radius=len as f64/2.0/scale;
        let lo=(c-radius)/span as f64;
        let hi=(c+radius)/span as f64;
        let start=lo as i32-i32::from((lo as i32 as f64)>lo)-margin;
        let end=hi as i32+i32::from((hi as i32 as f64)<hi)+margin;
        start..end
    };
    let distance=|t:Tile|{
        let x=(t.x+span/2) as f64-cx;
        let z=(t.z+span/2) as f64-cz;
        x*x+z*z
    };
    let mut n=0;
    for j in range(cz,height) {
        let z=j*span;
        if z<=-LIMIT-span || z>LIMIT {continue;}
        for i in range(cx,width) {
            let x=i*span;
            if x<=-LIMIT-span || x>LIMIT {continue;}
            if n>=capacity {return -1;}
            let t=Tile{x:x.max(-LIMIT),z:z.max(-LIMIT),step};
            let d=distance(t);
            let mut k=n;
            // Insertion sort keeps z/x order on ties. Only read initialized entries.
            unsafe {
                while k>0 && distance(*output.add(k-1))>d {
                    *output.add(k)=*output.add(k-1);
                    k-=1;
                }
                *output.add(k)=t;
            }
            n+=1;
        }
    }
    n as i32
}

// MSVC floating point marker for a DLL without a C runtime.
#[unsafe(no_mangle)]
pub static _fltused: i32 = 0x9875;
