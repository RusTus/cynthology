# Data shipped with Cairnstone

- `cities.tsv.gz`: towns with 15,000+ inhabitants (name, country, region, latitude, longitude, population),
  derived from [GeoNames](https://www.geonames.org) (`cities15000`, `countryInfo`, `admin1CodesASCII`),
  licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Districts of cities were left out.
  Used by Photos > Places to name the town a photo was taken in, on the NAS itself.

Downloaded when someone turns on face recognition in Photos (not shipped):

- OpenCV Zoo models `face_detection_yunet_2023mar.onnx` and `face_recognition_sface_2021dec.onnx`
  (https://github.com/opencv/opencv_zoo, Apache-2.0), checked against fixed SHA-256 sums (`faces.py`).
