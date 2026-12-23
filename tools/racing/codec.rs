// Private offline FSP codec. No game code or allocation across the ABI.
use std::slice;

#[no_mangle]
pub unsafe extern "C" fn unpack(data:*const u8,len:usize,buf:*mut u8,size:usize,bpp:usize)->usize {
    if !(1..=4).contains(&bpp) || size%bpp!=0 {return 0}
    let src=slice::from_raw_parts(data,len);
    let dst=slice::from_raw_parts_mut(buf,size);
    let (mut i,mut j)=(0,0);
    while i<len && j<size {
        let head=src[i]; i+=1;
        let n=((head&127) as usize+1)*bpp;
        let used=if head<128 {n} else {bpp};
        if used>len-i || n>size-j {return 0}
        if head<128 {
            dst[j..j+n].copy_from_slice(&src[i..i+n]);
        } else {
            for px in dst[j..j+n].chunks_exact_mut(bpp) {
                px.copy_from_slice(&src[i..i+bpp]);
            }
        }
        i+=used; j+=n;
    }
    j
}

#[no_mangle]
pub unsafe extern "C" fn pack(data:*const u8,len:usize,buf:*mut u8,size:usize,bpp:usize)->usize {
    if !(1..=4).contains(&bpp) || len%bpp!=0 {return 0}
    let s=slice::from_raw_parts(data,len);
    let d=slice::from_raw_parts_mut(buf,size);
    let (mut i,mut j)=(0,0);
    let pair=|p:usize| p+2*bpp<=len && s[p..p+bpp]==s[p+bpp..p+2*bpp];
    while i<len {
        let start=i;
        let repeat=pair(i);
        i+=bpp;
        if repeat {
            while i-start<128*bpp && pair(i-bpp) {i+=bpp}
        } else {
            while i<len && i-start<128*bpp && !pair(i) {i+=bpp}
        }
        let bytes=if repeat {bpp} else {i-start};
        if bytes+1>size-j {return 0}
        d[j]=((i-start)/bpp-1) as u8 | if repeat {128} else {0};
        d[j+1..j+1+bytes].copy_from_slice(&s[start..start+bytes]);
        j+=bytes+1;
    }
    j
}
