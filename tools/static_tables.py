"""Read-only ELF32 LE probes for the pinned 110 samples. No guest execution."""
import struct


def inspect_tables(data, service):
    """Parse dbus-glib NUL-separated records, including direction and ownership."""
    prefix = service['interface'].encode() + b'\0'
    tables = {}
    for chunk in data.split(prefix)[1:]:
        fields = chunk.split(b'\0\0', 1)[0].split(b'\0')
        if len(fields) < 2 or fields[1] not in (b'S', b'A'):
            continue
        name = fields[0].decode()
        args = iter(x.decode('ascii') for x in fields[2:])
        result = [[], []]
        for arg in args:
            direction = next(args)
            if direction == 'O':
                next(args)
                next(args)
            elif direction != 'I':
                raise ValueError(direction)
            result[direction == 'O'].append([arg, next(args)])
        if name in tables:
            raise ValueError(name)
        tables[name] = result
    return tables


def branches(data):
    # Bounded A32 windows, not inferred function boundaries.
    ph = struct.unpack_from('<I', data, 28)[0]
    size, count = struct.unpack_from('<HH', data, 42)
    segments = [struct.unpack_from('<8I', data, ph+i*size) for i in range(count)]
    result = {}
    for start, targets in [(0x3745c0,[0x3c0a2c]), (0x830268,[0x85a944]),
                           (0x85a944,[0x82d678,0x873d20,0x5fe1ec]),
                           (0x873d5c,[0x844124]), (0x8633c0,[0x844124]),
                           (0x844124,[0x860858,0x8618d4,0x8503a0,0x85d548])]:
        for va in range(start,start+0x800,4):
            pos, = [off+va-base for kind,off,base,_,length,_,flags,_ in segments
                    if kind == 1 and flags & 1 and base <= va <= base+length-4]
            word, = struct.unpack_from('<I',data,pos)
            if (word >> 24) & 15 == 11:
                dest = va + 8 + (((word & 0xffffff) ^ 0x800000) - 0x800000)*4
                if dest in targets:
                    result[hex(va)] = hex(dest)
    return result
