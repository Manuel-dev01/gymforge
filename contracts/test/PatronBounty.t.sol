// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {PatronBounty} from "../src/PatronBounty.sol";

/// The few cheatcodes used here, so that no library has to be vendored.
interface Vm {
    function prank(address) external;
    function deal(address, uint256) external;
    function warp(uint256) external;
    function expectRevert(bytes4) external;
    function assume(bool) external pure;
}

contract Reenter {
    PatronBounty private immutable target;
    uint256 public received;

    constructor(PatronBounty t) {
        target = t;
    }

    receive() external payable {
        ++received;
        for (uint256 id; id < target.bountyCount(); ++id) {
            try target.claim(id) {} catch {}
            try target.refund(id) {} catch {}
        }
        try target.sendFees() {} catch {}
    }

    function post(uint64 expiry) external payable returns (uint256) {
        return target.postBounty{value: msg.value}("tag", 0, expiry);
    }
}

contract Refuses {}

contract PatronBountyTest {
    Vm private constant vm = Vm(address(uint160(uint256(keccak256("hevm cheat code")))));

    address private constant V1 = address(0xA1);
    address private constant V2 = address(0xA2);
    address private constant V3 = address(0xA3);
    address private constant TREASURY = address(0x7EA);
    address private constant PATRON = address(0xBEEF);
    address private constant SMITH = address(0x5417);
    bytes32 private constant EP = keccak256("ep");
    bytes32 private constant TAG = "scheduling";

    PatronBounty private c;

    function setUp() public {
        c = new PatronBounty(_three(), 2, TREASURY, 500);
        vm.warp(1_800_000_000);
        vm.deal(PATRON, 100 ether);
    }

    function _three() private pure returns (address[] memory a) {
        a = new address[](3);
        (a[0], a[1], a[2]) = (V1, V2, V3);
    }

    function _expiry() private view returns (uint64) {
        return uint64(block.timestamp + 1 days);
    }

    function _post(uint256 amount) private returns (uint256) {
        vm.prank(PATRON);
        return c.postBounty{value: amount}(TAG, 6_000, _expiry());
    }

    function _attest(address who, uint256 id, bytes32 ep, address smith) private {
        vm.prank(who);
        c.attest(id, ep, smith, 8_000);
    }

    function _status(uint256 id) private view returns (PatronBounty.Status) {
        return c.bounty(id).status;
    }

    // ------------------------------------------------------------ happy path

    function test_postAttestClaim() public {
        uint256 id = _post(10 ether);
        _attest(V1, id, EP, SMITH);
        assert(_status(id) == PatronBounty.Status.Open);
        _attest(V3, id, EP, SMITH);
        assert(_status(id) == PatronBounty.Status.Awarded && c.bounty(id).epHash == EP);

        c.claim(id); // by a stranger
        assert(SMITH.balance == 9.5 ether && c.fees() == 0.5 ether);
        c.sendFees();
        assert(TREASURY.balance == 0.5 ether && address(c).balance == 0);
    }

    function test_refundAfterExpiry() public {
        uint256 id = _post(10 ether);
        _attest(V1, id, EP, SMITH); // one vote is not enough
        vm.expectRevert(PatronBounty.NotExpired.selector);
        c.refund(id);
        vm.warp(c.bounty(id).expiry);
        vm.expectRevert(PatronBounty.NotExpired.selector);
        c.refund(id);
        vm.warp(block.timestamp + 1);
        vm.prank(V2);
        vm.expectRevert(PatronBounty.Expired.selector);
        c.attest(id, EP, SMITH, 8_000);
        c.refund(id);
        assert(PATRON.balance == 100 ether);
        vm.expectRevert(PatronBounty.NotOpen.selector);
        c.refund(id);
    }

    function test_awardedBountyCannotBeRefunded() public {
        uint256 id = _post(1 ether);
        _attest(V1, id, EP, SMITH);
        _attest(V2, id, EP, SMITH);
        vm.warp(block.timestamp + 30 days);
        vm.expectRevert(PatronBounty.NotOpen.selector);
        c.refund(id);
        c.claim(id); // a Smith is paid however late they come
        vm.expectRevert(PatronBounty.NotAwarded.selector);
        c.claim(id);
    }

    // -------------------------------------------------------------- attesters

    function test_onlyAttestersVoteAndOnlyOnce() public {
        uint256 id = _post(1 ether);
        vm.prank(PATRON);
        vm.expectRevert(PatronBounty.NotAttester.selector);
        c.attest(id, EP, SMITH, 8_000);
        _attest(V1, id, EP, SMITH);
        _attest(V1, id, EP, SMITH);
        assert(_status(id) == PatronBounty.Status.Open);
    }

    function test_votesMustAgreeOnPackageAndSmithButNotOnTheScore() public {
        uint256 id = _post(1 ether);
        _attest(V1, id, EP, SMITH);
        _attest(V2, id, EP, address(0xBAD));
        assert(_status(id) == PatronBounty.Status.Open);
        _attest(V2, id, keccak256("other"), SMITH);
        assert(_status(id) == PatronBounty.Status.Open);
        vm.prank(V3);
        c.attest(id, EP, SMITH, 7_999); // another score, which is also high enough
        assert(_status(id) == PatronBounty.Status.Awarded && c.bounty(id).smith == SMITH);
    }

    function test_changingAVoteDoesNotLeaveTheOldOneBehind() public {
        uint256 id = _post(1 ether);
        _attest(V1, id, EP, SMITH);
        _attest(V1, id, keccak256("other"), SMITH);
        _attest(V2, id, EP, SMITH);
        assert(_status(id) == PatronBounty.Status.Open);
    }

    function test_scoreFloor() public {
        uint256 id = _post(1 ether);
        vm.prank(V1);
        vm.expectRevert(PatronBounty.ScoreTooLow.selector);
        c.attest(id, EP, SMITH, 5_999);
    }

    function test_onePackageWinsOnce() public {
        (uint256 a, uint256 b) = (_post(1 ether), _post(1 ether));
        _attest(V1, b, EP, SMITH);
        _attest(V1, a, EP, SMITH);
        _attest(V2, a, EP, SMITH);
        vm.prank(V2);
        vm.expectRevert(PatronBounty.AlreadyWon.selector);
        c.attest(b, EP, SMITH, 8_000);
    }

    // ----------------------------------------------------------- bad inputs

    function test_badBounties() public {
        uint64 ok = _expiry();
        vm.expectRevert(PatronBounty.BadBounty.selector);
        c.postBounty(TAG, 0, ok);
        vm.expectRevert(PatronBounty.BadBounty.selector);
        c.postBounty{value: 1}(TAG, 0, ok); // less than one rao
        vm.expectRevert(PatronBounty.BadBounty.selector);
        c.postBounty{value: 1 ether}(0, 0, ok);
        vm.expectRevert(PatronBounty.BadBounty.selector);
        c.postBounty{value: 1 ether}(TAG, 10_001, ok);
        vm.expectRevert(PatronBounty.BadBounty.selector);
        c.postBounty{value: 1 ether}(TAG, 0, uint64(block.timestamp + 1 minutes));
        vm.expectRevert(PatronBounty.BadBounty.selector);
        c.postBounty{value: 1 ether}(TAG, 0, uint64(block.timestamp + 365 days));
        vm.expectRevert(PatronBounty.BadBounty.selector);
        c.claim(0);
    }

    function test_badConfigurations() public {
        address[] memory a = _three();
        vm.expectRevert(PatronBounty.BadConfig.selector);
        new PatronBounty(a, 1, TREASURY, 500); // not a majority
        vm.expectRevert(PatronBounty.BadConfig.selector);
        new PatronBounty(a, 4, TREASURY, 500);
        vm.expectRevert(PatronBounty.BadConfig.selector);
        new PatronBounty(a, 2, TREASURY, 1_001);
        vm.expectRevert(PatronBounty.BadConfig.selector);
        new PatronBounty(a, 2, address(0), 500);
        a[2] = V1;
        vm.expectRevert(PatronBounty.BadConfig.selector);
        new PatronBounty(a, 2, TREASURY, 500);
    }

    // -------------------------------------------------------------- attacks

    function test_reentrancyPaysOnce() public {
        Reenter smith = new Reenter(c);
        uint256 id = _post(10 ether);
        uint256 other = _post(5 ether);
        _attest(V1, id, EP, address(smith));
        _attest(V2, id, EP, address(smith));
        c.claim(id);
        assert(smith.received() == 1 && address(smith).balance == 9.5 ether);
        assert(_status(other) == PatronBounty.Status.Open);
        // Its own call to sendFees() went through, which is harmless: fees only go to the treasury.
        assert(address(c).balance == 5 ether && TREASURY.balance == 0.5 ether);

        vm.deal(address(this), 1 ether);
        id = smith.post{value: 1 ether}(_expiry());
        vm.warp(block.timestamp + 2 days);
        c.refund(id);
        // Inside the refund it could trigger the patron's own refund of `other`, never a second one of its own.
        assert(address(smith).balance == 10.5 ether && PATRON.balance == 90 ether && address(c).balance == 0);
    }

    function test_aSmithThatCannotReceiveBlocksOnlyItself() public {
        address stuck = address(new Refuses());
        (uint256 a, uint256 b) = (_post(1 ether), _post(1 ether));
        _attest(V1, a, EP, stuck);
        _attest(V2, a, EP, stuck);
        vm.expectRevert(PatronBounty.TransferFailed.selector);
        c.claim(a);
        assert(_status(a) == PatronBounty.Status.Awarded);
        _attest(V1, b, keccak256("b"), SMITH);
        _attest(V2, b, keccak256("b"), SMITH);
        c.claim(b);
        assert(SMITH.balance == 0.95 ether);
    }

    // ----------------------------------------------------------------- fuzz

    function testFuzz_everyRaoIsAccountedFor(uint64 rao, uint16 fee) public {
        vm.assume(rao > 0 && rao < 1e15 && fee <= 1_000);
        c = new PatronBounty(_three(), 2, TREASURY, fee);
        uint256 amount = uint256(rao) * 1e9;
        vm.deal(PATRON, amount);
        uint256 id = _post(amount);
        _attest(V1, id, EP, SMITH);
        _attest(V2, id, EP, SMITH);
        c.claim(id);
        c.sendFees();
        assert(SMITH.balance + TREASURY.balance == amount && address(c).balance == 0);
        assert(TREASURY.balance % 1e9 == 0 && TREASURY.balance <= amount * fee / 10_000);
    }
}
