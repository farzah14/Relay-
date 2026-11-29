package com.relaydesktop.remote;

import com.google.zxing.BinaryBitmap;
import com.google.zxing.DecodeHintType;
import com.google.zxing.LuminanceSource;
import com.google.zxing.PlanarYUVLuminanceSource;
import com.google.zxing.ReaderException;
import com.google.zxing.common.GlobalHistogramBinarizer;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;

import java.util.Collections;
import java.util.Map;

final class QrImageDecoder {
    private static final Map<DecodeHintType, ?> HINTS =
            Collections.singletonMap(DecodeHintType.TRY_HARDER, Boolean.TRUE);

    private final QRCodeReader reader = new QRCodeReader();

    String decode(byte[] image, int width, int height) {
        if (image == null || width < 1 || height < 1 || (long) width * height > image.length) return null;
        LuminanceSource full = new PlanarYUVLuminanceSource(image, width, height, 0, 0, width, height, false);
        // The preview fills a portrait view. Cutting away the sides of the camera
        // image lets the thresholding focus on the code in the guide.
        int side = Math.min(width, height);
        LuminanceSource center = full.crop((width - side) / 2, (height - side) / 2, side, side);
        String result = read(new BinaryBitmap(new HybridBinarizer(center)));
        if (result == null) result = read(new BinaryBitmap(new GlobalHistogramBinarizer(center)));
        if (result == null && width != height) result = read(new BinaryBitmap(new HybridBinarizer(full)));
        if (result == null) result = read(new BinaryBitmap(new HybridBinarizer(center.invert())));
        if (result == null && width != height) result = read(new BinaryBitmap(new HybridBinarizer(full.invert())));
        return result;
    }

    private String read(BinaryBitmap bitmap) {
        try {
            return reader.decode(bitmap, HINTS).getText();
        } catch (ReaderException unreadable) {
            return null;
        }
    }
}
