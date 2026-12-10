// Paired WB cross-check. Windows are opened and closed by the job runner.
// The coordinates refer to raw pixels, never to the rendered overlay.
fields = split(getArgument(), "|");
if (fields.length!=9 || fields[0]!="WB1") exit("Expected a WB1 job");
labels = split(fields[3], ",");
refLane = parseInt(fields[4]);
count = labels.length;
signals = newArray(2*count);
valid = newArray(count);
ratios = newArray(count);
for (k=0; k<count; k++) valid[k]=1;
for (side=0; side<2; side++) {
    selectWindow(fields[1+side]);
    boxes = split(fields[7+side], ";");
    if (boxes.length!=count) exit("Unequal lane counts");
    if (bitDepth!=8 && bitDepth!=16) exit("Expected an 8-bit or 16-bit grayscale image");
    ceiling = pow(2,bitDepth)-1;
    sign = 1;
    if (fields[5+side]=="dark") sign=-1;
    if (is("Inverting LUT")) sign=-sign;
    for (k=0; k<count; k++) {
        box = split(boxes[k], ",");
        bw = parseInt(box[2]);
        bh = parseInt(box[3]);
        makeRectangle(parseInt(box[0]),parseInt(box[1]),bw,bh);
        getRawStatistics(np,avg,lo,hi);
        makeRectangle(parseInt(box[4]),parseInt(box[5]),bw,bh);
        getRawStatistics(nb,bg,blo,bhi);
        if (np!=bw*bh || nb!=np) exit("Clipped ROI");
        net = sign*(round(avg*np)-round(bg*nb));
        signals[k+side*count]=net;
        if (lo<=0 || hi>=ceiling || blo<=0 || bhi>=ceiling || net<=0) valid[k]=0;
    }
}
for (k=0; k<count; k++) {
    if (valid[k]) ratios[k]=signals[k]/signals[k+count];
}
refValue = 0;
if (refLane>0 && refLane<=count) refValue=ratios[refLane-1];
csvOut = "Lane,Sample,ReferenceLane,Target_over_IC,Fold_vs_reference,QC,Target_net,IC_net\n";
for (k=0; k<count; k++) {
    ratioText = "";
    foldText = "";
    qcText = "review";
    if (valid[k]) {
        ratioText=d2s(ratios[k],9);
        if (refValue>0) foldText=d2s(ratios[k]/refValue,9);
        qcText="ok";
        if (refLane>0 && refValue==0) qcText="invalid_reference";
    }
    csvOut=csvOut+(k+1)+","+labels[k]+","+refLane+","+ratioText+","+foldText+","+qcText+","+d2s(signals[k],0)+","+d2s(signals[k+count],0)+"\n";
}
return csvOut;
